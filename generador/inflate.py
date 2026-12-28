"""Descompresor zlib/deflate en Brainfuck, emitido con macros de bfasm.

El código generado por `emitir_inflate` descomprime un flujo RFC 1950/1951
(zlib con cabecera o deflate crudo) que esté en la cinta, y escribe los bytes
descomprimidos en otra zona de la cinta. No usa la entrada ni la salida
estándar.

API pública:
  - `emitir_inflate(b, src, src_len, dst, out_len, work, src_off=None,
    dst_off=None, src_resta=False)`: añade a `b` (un `bfasm.BF`) el código que
    descomprime el flujo que empieza en `src` y deja la salida contigua en
    `dst` y su longitud en la celda `out_len`. `src_len` se acepta por
    compatibilidad y no hace falta que sea exacto. `work` es una zona de
    trabajo a cero, disjunta de `src`, `dst` y `out_len`, que se destruye. El
    estado ocupa 1242 celdas desde `work`; el pasillo dinámico empieza en
    `work + DESPLAZAMIENTO_CORREDOR` y necesita tantas celdas libres a la
    derecha como el mayor índice usado (el tamaño de la entrada comprimida y
    el de la salida descomprimida). Por eso es cómodo colocar `src` y `dst`
    por debajo de `work`. Con `src_off` (celda con un desplazamiento) el
    flujo comienza en `src[src_off + i]`; con `dst_off` la salida comienza en
    `dst[dst_off + i]` y `out_len` recibe el índice final
    (`dst_off` + bytes producidos); con `src_resta` cada byte leído de `src`
    se decrementa (para fuentes guardadas como byte + 1).
  - `DESPLAZAMIENTO_CORREDOR`: desplazamiento del pasillo dentro de `work`.

El puntero se mueve con las macros de `bfasm` para las variables estáticas y
con código relativo para las lecturas y escrituras indexadas por un índice
dinámico. Para indexar una zona se camina `indice + 1` celdas por el pasillo
dejando marcas de 1, se salta una distancia constante hasta la celda deseada
y se vuelve limpiando las marcas. La escritura lleva el valor junto al
índice en una celda paralela del pasillo. Las celdas SCRATCH y SCRATCH2 de
bfasm se mantienen a cero. Con `b.arena` el pasillo usa las celdas impares
(huecos) contiguas a los índices de la arena y no necesita reservar una zona
contigua: `leer_dinamico` y `escribir_dinamico` traducen base, índice,
salida, valor y temporal con `b._fis` y conservan las celdas pares; el
desplazamiento fijo hasta la base se hace con un contador compacto en las
celdas impares. El cuerpo de cada acceso va envuelto entre dos marcas
canónicas de `>`/`<` (con los parámetros en pares `+-`/`-+`), de modo que
`bf2c.py` lo reconoce y lo baja a un acceso C indexado O(1) del tipo
`base + 2 * indice`; en un intérprete Brainfuck corriente las marcas no hacen
nada y el acceso no se calcula, porque el cuerpo lento ya no se emite. El antiguo `b.hueco`
sin arena equivale al mapa físico 2*x.
"""

import arit_puro
import indice
from bfasm import BF
import tarjetas


DESPLAZAMIENTO_CORREDOR = 1260
TAMANO_ESTADO = 1242


def _mov(d):
    """Cadena de > o < que desplaza el puntero d celdas."""
    if d > 0:
        return '>' * d
    return '<' * (-d)


def poner(b, addr, val, tmp=None):
    """addr = val. `tmp` es un temporal a cero si val > 2000."""
    b.clear(addr)
    if val <= 2000:
        b.add(addr, val)
        return
    assert tmp is not None
    b.clear(tmp)
    b.at(addr)
    digitos = str(val)
    b.emit('+' * int(digitos[0]))
    for ch in digitos[1:]:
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
            b.emit('+' * d)


def _copiar(b, src, dst, tmp):
    """dst += src; conserva src y deja tmp a cero."""
    b.clear(tmp)
    b.copy(src, dst, tmp)


def sumar_celda(b, dst, src, tmp, aux):
    """dst += src, conservando src. tmp y aux deben valer 0."""
    b.clear(tmp)
    b.clear(aux)
    b.copy(src, tmp, aux)
    b.while_(tmp, lambda: (b.add(dst, 1), b.sub(tmp, 1)))


def restar_celda(b, dst, src, tmp, aux):
    """dst -= src, conservando src. tmp y aux deben valer 0."""
    b.clear(tmp)
    b.clear(aux)
    b.copy(src, tmp, aux)
    b.while_(tmp, lambda: (b.sub(dst, 1), b.sub(tmp, 1)))


def doblar(b, addr, tmp, aux):
    """addr *= 2. Deja tmp y aux a cero."""
    b.clear(tmp)
    b.clear(aux)
    b.copy(addr, tmp, aux)
    b.clear(addr)
    b.copy(tmp, addr, aux)
    b.copy(tmp, addr, aux)
    b.clear(tmp)


def menor(b, a, c, out, t, u, tmp, scratch):
    """out = 1 si a < c, si no 0. Conserva a y c; deja los temporales a cero."""
    b.clear(t)
    b.clear(u)
    b.clear(tmp)
    b.clear(scratch)
    b.lt(a, c, out, t, u, tmp, scratch=scratch)


def es_cero(b, a, out, tmp, scratch):
    """out = 1 si a == 0, si no 0. Conserva a; deja tmp y scratch a cero."""
    b.clear(tmp)
    b.clear(scratch)
    b.is_zero(a, out, tmp, scratch=scratch)


def es_no_cero(b, a, out, tmp, scratch):
    """out = 1 si a != 0, si no 0. Conserva a; deja tmp y scratch a cero."""
    b.clear(tmp)
    b.clear(scratch)
    b.is_nonzero(a, out, tmp, scratch=scratch)


def si(b, cond, body):
    """Ejecuta body si cond != 0 y consume cond."""
    b.if_(cond, body)


def mientras(b, cond, body):
    """Repite body mientras cond != 0."""
    b.while_(cond, body)


def _goto_fisico(b, p):
    if p > b.pos:
        b.raw('>' * (p - b.pos))
    elif p < b.pos:
        b.raw('<' * (b.pos - p))


def _copia_fisica(b, src, dst, tmp):
    _goto_fisico(b, src)
    b.emit('[')
    _goto_fisico(b, dst)
    b.emit('+')
    _goto_fisico(b, tmp)
    b.emit('+')
    _goto_fisico(b, src)
    b.emit('-')
    b.emit(']')
    _goto_fisico(b, tmp)
    b.emit('[')
    _goto_fisico(b, src)
    b.emit('+')
    _goto_fisico(b, tmp)
    b.emit('-')
    b.emit(']')


def _caminante(s):
    der = '>' * s
    izq = '<' * s
    paso = '[' + '-' + der + '+' + izq + ']'
    return '[' + '-' + paso + '+' + der * 2 + paso + izq + ']'


def _desplaza(s):
    der = '>' * s
    izq = '<' * s
    return '[' + '-' + der + '[' + '-' + izq + '+' + der + ']' + izq * 2 + ']' + der


def _mover(b, destino):
    """Mueve el puntero de b.pos a destino (coordenadas físicas)."""
    d = destino - b.pos
    if d > 0:
        b.raw('>' * d)
    elif d < 0:
        b.raw('<' * (-d))


def _copiar_pos(b, src, dst, tmp):
    """dst += src conservando src; deja tmp a cero y el puntero en tmp."""
    _mover(b, src)
    b.raw('[')
    _mover(b, dst)
    b.raw('+')
    _mover(b, tmp)
    b.raw('+')
    _mover(b, src)
    b.raw('-]')
    _mover(b, tmp)
    b.raw('[')
    _mover(b, src)
    b.raw('+')
    _mover(b, tmp)
    b.raw('-]')


class _Rel:
    def __init__(self):
        self.s = []
        self.p = 0

    def goto(self, q):
        d = q - self.p
        if d > 0:
            self.s.append('>' * d)
        elif d < 0:
            self.s.append('<' * (-d))
        self.p = q

    def txt(self):
        return ''.join(self.s)


def _set_rel(r, addr, val, tmp):
    r.goto(addr)
    if val <= 20:
        if val:
            r.s.append('+' * val)
        return
    digitos = str(val)
    r.s.append('+' * int(digitos[0]))
    for ch in digitos[1:]:
        d = int(ch)
        r.goto(addr)
        r.s.append('[-')
        r.goto(tmp)
        r.s.append('+' * 10)
        r.goto(addr)
        r.s.append(']')
        r.goto(tmp)
        r.s.append('[-')
        r.goto(addr)
        r.s.append('+')
        r.goto(tmp)
        r.s.append(']')
        r.goto(addr)
        if d:
            r.s.append('+' * d)


def _copiar_rel(r, src, dst, tmp):
    r.goto(src)
    r.s.append('[')
    r.goto(dst)
    r.s.append('+')
    r.goto(tmp)
    r.s.append('+')
    r.goto(src)
    r.s.append('-]')
    r.goto(tmp)
    r.s.append('[')
    r.goto(src)
    r.s.append('+')
    r.goto(tmp)
    r.s.append('-]')


def _leer_rel(m):
    r = _Rel()
    if m > 0:
        _set_rel(r, 0, m, 2)
        r.goto(0)
        r.s.append('[-[->>+<<]+>>]')
        r.p = 2 * m
        q = 2 * m
        t = q + 1
        r.goto(t)
        _copiar_rel(r, t, q, q + 2)
        r.goto(q - 2)
        r.s.append(_desplaza(2))
        r.p = 0
        r.goto(-2)
    else:
        r.goto(1)
        _copiar_rel(r, 1, 0, 2)
        r.goto(-2)
    return r.txt()


def _escribir_rel(m):
    r = _Rel()
    if m > 0:
        _set_rel(r, 0, m, 2)
    r.goto(4)
    r.s.append('[-<<+>>]')
    r.goto(0)
    if m > 0:
        r.s.append('[->>[->>+<<]<<[->>+<<]>>]')
        r.p = 2 * m
    q = 2 * m
    t = q + 1
    r.goto(t)
    r.s.append('[-]')
    r.goto(q + 2)
    r.s.append('[-<+>]')
    _set_rel(r, q + 2, m + 1, q + 4)
    r.s.append('[-[-<<+>>]<<]')
    r.p = 0
    r.goto(0)
    return r.txt()


def _acceso(b, escribir, base, idx, otro, sent=1):
    """otro = tabla[idx], o tabla[idx] = otro; sent -1: hacia direcciones bajas."""
    s, pos = arit_puro.acceso(escribir, b.pos, b._fis(base), b._fis(idx),
                              b._fis(otro), b._salto, sent)
    b.emit(s)
    b.pos = pos


def leer_dinamico(b, base, idx, out, tmp):
    """out = base[idx] en la arena dinámica de celdas pares."""
    b.clear(tmp)
    if b.solo:
        return
    idxp = b._fis(idx)
    outp = b._fis(out)
    tmpp = b._fis(tmp)
    basep = b._fis(base)
    CA = idxp - 1
    if b.arena is None and b.mapa is None:
        _goto_fisico(b, outp)
        b.emit('[-]')
        _copia_fisica(b, idxp, CA, tmpp)
        _goto_fisico(b, CA)
        b.emit('+')
        b.pos = CA
        b.emit(_caminante(2))
        K = basep - CA - 2
        r = BF()
        r.pos = 0
        r.at(K)
        r.copy(K, 0, 2)
        r.at(-2)
        b.emit(r.texto())
        b.emit(_desplaza(2))
        b.pos = CA
        _copia_fisica(b, CA, outp, tmpp)
        _goto_fisico(b, CA)
        b.emit('[-]')
        b.pos = CA
        return
    # Brainfuck estándar; bf2c baja la secuencia entera a un acceso O(1)
    _acceso(b, False, base, idx, out)


def escribir_dinamico(b, base, idx, val, tmp):
    """base[idx] = val en la arena dinámica de celdas pares."""
    b.clear(tmp)
    if b.solo:
        return
    idxp = b._fis(idx)
    valp = b._fis(val)
    tmpp = b._fis(tmp)
    basep = b._fis(base)
    CA = idxp - 1
    if b.arena is None and b.mapa is None:
        _copia_fisica(b, idxp, CA, tmpp)
        _goto_fisico(b, CA)
        b.emit('+')
        c2 = CA + 4
        _copia_fisica(b, valp, c2, tmpp)
        _goto_fisico(b, CA)
        b.pos = CA
        b.emit(_caminante(2))
        K = basep - CA - 2
        r = BF()
        r.pos = 0
        r.at(K)
        r.emit('[-]')
        r.at(4)
        r.emit('[')
        r.emit('-')
        r.at(K)
        r.emit('+')
        r.at(4)
        r.emit(']')
        r.at(0)
        b.emit(r.texto())
        b.emit('<<[-<<]')
        b.pos = CA - 2
        return
    _acceso(b, True, base, idx, val)


def _leer_dinamico(b, C, base, idx, out):
    """out = base[idx]. Conserva base e idx. Deja el pasillo a cero."""
    if b.solo or b.mapa is not None or b.arena is not None or b.hueco:
        leer_dinamico(b, base, idx, out, C['TMP'])
        return
    A = C['CORREDOR']
    TMP = C['TMP']
    for d in range(4):
        b.clear(A + d)
    b.clear(TMP)
    b.copy(idx, A, TMP)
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
    b.copy(A, out, TMP)
    b.clear(A)


def _escribir_dinamico(b, C, base, idx, val):
    """base[idx] = val. Conserva idx y val. Deja el pasillo a cero."""
    if b.solo or b.mapa is not None or b.arena is not None or b.hueco:
        escribir_dinamico(b, base, idx, val, C['TMP'])
        return
    A = C['CORREDOR']
    TMP = C['TMP']
    for d in range(4):
        b.clear(A + d)
    b.clear(TMP)
    b.copy(idx, A, TMP)
    b.add(A, 1)
    b.clear(A + 2)
    b.copy(val, A + 2, TMP)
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


def _igual(b, C, a, val, out):
    """out = 1 si a == val, si no 0. Conserva a; deja temporales a cero."""
    if indice.igual_k(b, a, val, out, C['TMP'], C['TMP2'], C['TMP3']):
        return
    b.clear(C['TMP'])
    b.clear(C['TMP2'])
    b.copy(a, C['TMP'], C['TMP2'])
    b.sub(C['TMP'], val)
    es_cero(b, C['TMP'], out, C['TMP2'], C['TMP3'])
    b.clear(C['TMP'])


def _construir_tabla(b, C, lens, num, cnt, sim, maxlen):
    """Rellena cnt[0..maxlen] y sim (símbolos por longitud) desde lens."""
    for k in range(maxlen + 1):
        b.clear(cnt + k)
    poner(b, C['NUM'], num)
    poner(b, C['I'], 0)
    menor(b, C['I'], C['NUM'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _cuenta_lens(b, C, lens, cnt))
    b.clear(C['POS'])
    poner(b, C['KLEN'], 1)
    poner(b, C['CONST'], maxlen + 1)
    menor(b, C['KLEN'], C['CONST'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _paso_ordena(b, C, lens, sim, maxlen))


def _paso_ordena(b, C, lens, sim, maxlen):
    poner(b, C['I'], 0)
    menor(b, C['I'], C['NUM'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _ordena_lens(b, C, lens, sim))
    b.add(C['KLEN'], 1)
    poner(b, C['CONST'], maxlen + 1)
    menor(b, C['KLEN'], C['CONST'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _cuenta_lens(b, C, lens, cnt):
    _leer_dinamico(b, C, lens, C['I'], C['L'])
    _leer_dinamico(b, C, cnt, C['L'], C['VAL'])
    b.add(C['VAL'], 1)
    _escribir_dinamico(b, C, cnt, C['L'], C['VAL'])
    b.add(C['I'], 1)
    menor(b, C['I'], C['NUM'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _igual_celda(b, C, a, otra, out):
    """out = 1 si a == otra, si no 0. Conserva a y otra."""
    if indice.igual(b, a, otra, out, C['TMP'], C['TMP2'], C['TMP3']):
        return
    b.clear(C['TMP'])
    b.clear(C['TMP2'])
    b.copy(a, C['TMP'], C['TMP2'])
    restar_celda(b, C['TMP'], otra, C['TMP2'], C['TMP3'])
    es_cero(b, C['TMP'], out, C['TMP2'], C['TMP3'])
    b.clear(C['TMP'])


def _ordena_lens(b, C, lens, sim):
    _leer_dinamico(b, C, lens, C['I'], C['L'])
    _igual_celda(b, C, C['L'], C['KLEN'], C['EQ'])

    def escribe():
        _escribir_dinamico(b, C, sim, C['POS'], C['I'])
        b.add(C['POS'], 1)
    si(b, C['EQ'], escribe)
    b.add(C['I'], 1)
    menor(b, C['I'], C['NUM'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _quita_sesgo(b, C, cell):
    """Resta el +1 de la entrada; una celda a 0 es el final del fichero."""
    def fin():
        b.add(cell, 1)
        poner(b, C['ABORTA'], 1, C['TMP'])
    es_cero(b, cell, C['TOMA_OK'], C['TMP'], C['TMP2'])
    si(b, C['TOMA_OK'], fin)
    b.sub(cell, 1)


def _carga_byte(b, C, src):
    _tomar_entrada(b, C, C['EI_OK'])
    _leer = C.get('SRC_LEER')
    def lee():
        if _leer is not None:
            _leer(b, C, C['SRCPOS'], C['CUR'])
        else:
            _leer_dinamico(b, C, src, C['SRCPOS'], C['CUR'])
            if C.get('SRC_RESTA'):
                _quita_sesgo(b, C, C['CUR'])
        b.add(C['SRCPOS'], 1)
        poner(b, C['NBITS'], 8)
    _si_val(b, C, C['EI_OK'], lee)
    def agota():
        # bits de relleno a cero; ABORTA ya está puesto y los bucles salen
        b.clear(C['CUR'])
        poner(b, C['NBITS'], 8)
    _si_no_val(b, C, C['EI_OK'], agota)


def _divide2(b, C):
    b.clear(C['F2'])
    menor(b, C['CUR'], C['DOS'], C['LESS'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    es_cero(b, C['LESS'], C['GE'], C['TMP'], C['TMP2'])

    def resta():
        b.sub(C['CUR'], 2)
        b.add(C['DV'], 1)
        poner(b, C['F2'], 1)
    si(b, C['GE'], resta)


def _leer_bit(b, C, src):
    """Lee un bit LSB-first de src y lo deja en BIT."""
    es_cero(b, C['NBITS'], C['FLAG'], C['TMP'], C['TMP2'])
    si(b, C['FLAG'], lambda: _carga_byte(b, C, src))
    poner(b, C['DV'], 0)
    poner(b, C['F2'], 1)
    b.while_(C['F2'], lambda: _divide2(b, C))
    poner(b, C['BIT'], 0)
    _copiar(b, C['CUR'], C['BIT'], C['TMP'])
    b.clear(C['CUR'])
    _copiar(b, C['DV'], C['CUR'], C['TMP'])
    b.clear(C['DV'])
    b.sub(C['NBITS'], 1)


def _leer_bits_din(b, C, ncell, out):
    """out = ncell bits LSB-first; ncell es una celda."""
    poner(b, out, 0)
    poner(b, C['P'], 1)
    poner(b, C['BITI'], 0)
    menor(b, C['BITI'], ncell, C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _paso_bits_din(b, C, ncell, out))


def _paso_bits_din(b, C, ncell, out):
    _leer_bit(b, C, C['SRC'])

    def suma():
        _copiar(b, C['P'], out, C['TMP'])
    si(b, C['BIT'], suma)
    doblar(b, C['P'], C['TMP'], C['TMP2'])
    b.add(C['BITI'], 1)
    menor(b, C['BITI'], ncell, C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _leer_bits(b, C, n, out):
    """out = n bits LSB-first; n es una constante."""
    poner(b, C['NCONT'], n)
    _leer_bits_din(b, C, C['NCONT'], out)


def _decodificar(b, C, cnt, sim, maxbits, out):
    """Decodifica un símbolo Huffman canónico en out."""
    poner(b, C['D'], 0)
    poner(b, C['IDX'], 0)
    poner(b, C['LEN'], 1)
    poner(b, C['FOUND'], 0)
    poner(b, C['LIM'], maxbits + 1)
    poner(b, C['SEGUIR'], 1)
    b.while_(C['SEGUIR'], lambda: _paso_decod(b, C, cnt, sim, maxbits, out))


def _paso_decod(b, C, cnt, sim, maxbits, out):
    _leer_bit(b, C, C['SRC'])
    doblar(b, C['D'], C['TMP'], C['TMP2'])
    _copiar(b, C['BIT'], C['D'], C['TMP'])
    _leer_dinamico(b, C, cnt, C['LEN'], C['CNT'])
    menor(b, C['D'], C['CNT'], C['LESS'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    es_cero(b, C['LESS'], C['GE'], C['TMP'], C['TMP2'])

    def acierta():
        poner(b, C['RANK'], 0)
        _copiar(b, C['IDX'], C['RANK'], C['TMP'])
        _copiar(b, C['D'], C['RANK'], C['TMP'])
        _leer_dinamico(b, C, sim, C['RANK'], out)
        poner(b, C['FOUND'], 1)
    si(b, C['LESS'], acierta)

    def falla():
        restar_celda(b, C['D'], C['CNT'], C['TMP'], C['TMP2'])
        _copiar(b, C['CNT'], C['IDX'], C['TMP'])
        b.add(C['LEN'], 1)
    si(b, C['GE'], falla)
    es_cero(b, C['FOUND'], C['F1'], C['TMP'], C['TMP2'])
    menor(b, C['LEN'], C['LIM'], C['F3'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.clear(C['SEGUIR'])
    si(b, C['F1'], lambda: _copiar(b, C['F3'], C['SEGUIR'], C['TMP']))
    b.clear(C['F3'])


def _paso_almacenado(b, C, src, dst):
    b.clear(C['NBITS'])
    b.clear(C['CUR'])
    _leer_bits(b, C, 16, C['LARGO'])
    _leer_bits(b, C, 16, C['DIST'])
    b.while_(C['LARGO'], lambda: _byte_almacenado(b, C, src, dst))


def _byte_almacenado(b, C, src, dst):
    _hace_sitio(b, C)
    _tomar_entrada(b, C, C['EI_OK'])
    _leer = C.get('SRC_LEER')
    def lee():
        if _leer is not None:
            _leer(b, C, C['SRCPOS'], C['BYTE'])
        else:
            _leer_dinamico(b, C, src, C['SRCPOS'], C['BYTE'])
            if C.get('SRC_RESTA'):
                _quita_sesgo(b, C, C['BYTE'])
        b.add(C['SRCPOS'], 1)
        _escribir_salida(b, C, C['BYTE'])
    _si_val(b, C, C['EI_OK'], lee)
    es_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    def avanza():
        b.sub(C['LARGO'], 1)
    si(b, C['FLAG'], avanza)
    es_no_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    def corta():
        b.clear(C['LARGO'])
    si(b, C['FLAG'], corta)


def _tabla_fija(b, C):
    for i in range(288):
        if i < 144:
            v = 8
        elif i < 256:
            v = 9
        elif i < 280:
            v = 7
        else:
            v = 8
        poner(b, C['LEN_LL'] + i, v)
    for i in range(32):
        poner(b, C['LEN_D'] + i, 5)
    _construir_tabla(b, C, C['LEN_LL'], 288, C['CNT_LL'], C['SIM_LL'], 15)
    _construir_tabla(b, C, C['LEN_D'], 32, C['CNT_D'], C['SIM_D'], 15)


ORDEN_CL = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]


def _tabla_dinamica(b, C):
    _leer_bits(b, C, 5, C['HLIT'])
    b.add(C['HLIT'], 257)
    _leer_bits(b, C, 5, C['HDIST'])
    b.add(C['HDIST'], 1)
    _leer_bits(b, C, 4, C['HCLEN'])
    b.add(C['HCLEN'], 4)
    for i in range(19):
        b.clear(C['LEN_CL'] + i)
        poner(b, C['ORDEN'] + i, ORDEN_CL[i])
    poner(b, C['I'], 0)
    menor(b, C['I'], C['HCLEN'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _paso_cl(b, C))
    _construir_tabla(b, C, C['LEN_CL'], 19, C['CNT_CL'], C['SIM_CL'], 7)
    for i in range(320):
        b.clear(C['LC'] + i)
    for i in range(288):
        b.clear(C['LEN_LL'] + i)
    for i in range(32):
        b.clear(C['LEN_D'] + i)
    poner(b, C['J'], 0)
    poner(b, C['PREV'], 0)
    b.clear(C['TOTAL'])
    _copiar(b, C['HLIT'], C['TOTAL'], C['TMP'])
    _copiar(b, C['HDIST'], C['TOTAL'], C['TMP'])
    menor(b, C['J'], C['TOTAL'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _paso_longitudes(b, C))
    poner(b, C['I'], 0)
    menor(b, C['I'], C['HLIT'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _copia_lit(b, C))
    poner(b, C['I'], 0)
    menor(b, C['I'], C['HDIST'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    b.while_(C['SEGUIR'], lambda: _copia_dist(b, C))
    _construir_tabla(b, C, C['LEN_LL'], 288, C['CNT_LL'], C['SIM_LL'], 15)
    _construir_tabla(b, C, C['LEN_D'], 32, C['CNT_D'], C['SIM_D'], 15)


def _paso_cl(b, C):
    _leer_bits(b, C, 3, C['VAL'])
    _leer_dinamico(b, C, C['ORDEN'], C['I'], C['IDX2'])
    _escribir_dinamico(b, C, C['LEN_CL'], C['IDX2'], C['VAL'])
    b.add(C['I'], 1)
    menor(b, C['I'], C['HCLEN'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _copia_lit(b, C):
    _leer_dinamico(b, C, C['LC'], C['I'], C['L'])
    _escribir_dinamico(b, C, C['LEN_LL'], C['I'], C['L'])
    b.add(C['I'], 1)
    menor(b, C['I'], C['HLIT'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _copia_dist(b, C):
    b.clear(C['IDX2'])
    _copiar(b, C['HLIT'], C['IDX2'], C['TMP'])
    sumar_celda(b, C['IDX2'], C['I'], C['TMP'], C['TMP2'])
    _leer_dinamico(b, C, C['LC'], C['IDX2'], C['VAL'])
    _escribir_dinamico(b, C, C['LEN_D'], C['I'], C['VAL'])
    b.add(C['I'], 1)
    menor(b, C['I'], C['HDIST'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _paso_longitudes(b, C):
    _decodificar(b, C, C['CNT_CL'], C['SIM_CL'], 7, C['SYM'])
    b.clear(C['ISREP'])
    _igual(b, C, C['SYM'], 16, C['FLAG'])

    def es16():
        b.clear(C['REPVAL'])
        _copiar(b, C['PREV'], C['REPVAL'], C['TMP'])
        poner(b, C['REPBITS'], 2)
        poner(b, C['REPBASE'], 3)
        poner(b, C['ISREP'], 1)
    si(b, C['FLAG'], es16)
    _igual(b, C, C['SYM'], 17, C['FLAG'])

    def es17():
        b.clear(C['REPVAL'])
        b.clear(C['PREV'])
        poner(b, C['REPBITS'], 3)
        poner(b, C['REPBASE'], 3)
        poner(b, C['ISREP'], 1)
    si(b, C['FLAG'], es17)
    _igual(b, C, C['SYM'], 18, C['FLAG'])

    def es18():
        b.clear(C['REPVAL'])
        b.clear(C['PREV'])
        poner(b, C['REPBITS'], 7)
        poner(b, C['REPBASE'], 11)
        poner(b, C['ISREP'], 1)
    si(b, C['FLAG'], es18)
    si(b, C['ISREP'], lambda: _repite_din(b, C))
    poner(b, C['CONST'], 16)
    menor(b, C['SYM'], C['CONST'], C['LESS'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    si(b, C['LESS'], lambda: _escribe_longitud(b, C, C['SYM']))


def _escribe_longitud(b, C, valor):
    _escribir_dinamico(b, C, C['LC'], C['J'], valor)
    b.add(C['J'], 1)
    b.clear(C['PREV'])
    _copiar(b, valor, C['PREV'], C['TMP'])
    menor(b, C['J'], C['TOTAL'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])


def _repite_din(b, C):
    _leer_bits_din(b, C, C['REPBITS'], C['LARGO'])
    sumar_celda(b, C['LARGO'], C['REPBASE'], C['TMP'], C['TMP2'])
    b.while_(C['LARGO'], lambda: _paso_repite(b, C))


def _paso_repite(b, C):
    # Tope lógico del array LC: si una repetición malformada excede TOTAL,
    # se escribe solo mientras J < TOTAL y se corta el bucle de repetición.
    # Sin esto, LC[J] podía salirse de las 320 celdas de LC y pisar estado.
    menor(b, C['J'], C['TOTAL'], C['SEGUIR'],
          C['L0'], C['L1'], C['L2'], C['L3'])

    def dentro():
        _escribir_dinamico(b, C, C['LC'], C['J'], C['REPVAL'])
        b.add(C['J'], 1)
        b.sub(C['LARGO'], 1)
        menor(b, C['J'], C['TOTAL'], C['SEGUIR'],
              C['L0'], C['L1'], C['L2'], C['L3'])
        es_cero(b, C['SEGUIR'], C['FLAG'], C['TMP'], C['TMP2'])
        si(b, C['FLAG'], lambda: b.clear(C['LARGO']))
    _si_val(b, C, C['SEGUIR'], dentro)

    def fuera():
        b.clear(C['LARGO'])
    _si_no_val(b, C, C['SEGUIR'], fuera)


LBASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
         35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
LEXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
          3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0]
DBASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
         257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193,
         12289, 16385, 24577]
DEXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
          7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13]


def _largo(b, C):
    poner(b, C['BASEL'], 0)
    poner(b, C['EXTRAL'], 0)
    for k in range(29):
        _igual(b, C, C['SYM'], 257 + k, C['EQ'])

        def fija(k=k):
            poner(b, C['BASEL'], LBASE[k])
            poner(b, C['EXTRAL'], LEXTRA[k])
        si(b, C['EQ'], fija)
    _leer_bits_din(b, C, C['EXTRAL'], C['VAL'])
    poner(b, C['LARGO'], 0)
    _copiar(b, C['BASEL'], C['LARGO'], C['TMP'])
    _copiar(b, C['VAL'], C['LARGO'], C['TMP'])
    b.clear(C['VAL'])


def _distancia(b, C):
    poner(b, C['BASED'], 0)
    poner(b, C['EXTRAD'], 0)
    for k in range(30):
        _igual(b, C, C['SYM'], k, C['EQ'])

        def fija(k=k):
            poner(b, C['BASED'], DBASE[k], C['TMP'])
            poner(b, C['EXTRAD'], DEXTRA[k], C['TMP'])
        si(b, C['EQ'], fija)
    _leer_bits_din(b, C, C['EXTRAD'], C['VAL'])
    poner(b, C['DIST'], 0)
    _copiar(b, C['BASED'], C['DIST'], C['TMP'])
    _copiar(b, C['VAL'], C['DIST'], C['TMP'])
    b.clear(C['VAL'])


def _copia(b, C):
    _largo(b, C)
    _decodificar(b, C, C['CNT_D'], C['SIM_D'], 15, C['SYM'])
    _distancia(b, C)
    # Valida la distancia antes de restar (DIST=0 o DIST>DSTPOS -> aborta).
    es_cero(b, C['DIST'], C['FLAG'], C['TMP'], C['TMP2'])
    def mala_dist():
        poner(b, C['ABORTA'], 1, C['TMP'])
        b.clear(C['LARGO'])
    si(b, C['FLAG'], mala_dist)
    menor(b, C['DSTPOS'], C['DIST'], C['LESS'],
          C['L0'], C['L1'], C['L2'], C['L3'])
    si(b, C['LESS'], mala_dist)
    es_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    def copia_ok():
        poner(b, C['SRCIDX'], 0)
        _copiar(b, C['DSTPOS'], C['SRCIDX'], C['TMP'])
        restar_celda(b, C['SRCIDX'], C['DIST'], C['TMP'], C['TMP2'])
        b.while_(C['LARGO'], lambda: _paso_copia(b, C))
    si(b, C['FLAG'], copia_ok)


def _paso_copia(b, C):
    _leer_dinamico(b, C, C['DST'], C['SRCIDX'], C['BYTE'])
    _escribir_salida(b, C, C['BYTE'])
    b.add(C['SRCIDX'], 1)
    b.sub(C['LARGO'], 1)
    def corta():
        b.clear(C['LARGO'])
    es_no_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    si(b, C['FLAG'], corta)


def _literal(b, C):
    _escribir_salida(b, C, C['SYM'])


def _bloque_comprimido(b, C):
    poner(b, C['CONT2'], 1)
    b.while_(C['CONT2'], lambda: _paso_simbolo(b, C))


def _hace_sitio(b, C):
    """Si no cabe ya la copia más larga, `vacia`"""
    if C['VACIA'] is None:
        return
    poner(b, C['CONST'], 258)
    menor(b, C['RESTA_OUT'], C['CONST'], C['LESS'],
          C['L0'], C['L1'], C['L2'], C['L3'])

    def sin_sitio():
        _copiar(b, C['DSTPOS'], C['RESTA_OUT'], C['TMP'])
        C['VACIA'](C['DSTPOS'])
        restar_celda(b, C['RESTA_OUT'], C['DSTPOS'], C['TMP'], C['TMP2'])
    si(b, C['LESS'], sin_sitio)


def _paso_simbolo(b, C):
    _hace_sitio(b, C)
    es_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    def cuerpo():
        _decodificar(b, C, C['CNT_LL'], C['SIM_LL'], 15, C['SYM'])
        poner(b, C['CONST'], 256)
        menor(b, C['SYM'], C['CONST'], C['LESS'],
              C['L0'], C['L1'], C['L2'], C['L3'])
        es_cero(b, C['LESS'], C['GE'], C['TMP'], C['TMP2'])
        si(b, C['LESS'], lambda: _literal(b, C))
        si(b, C['GE'], lambda: _no_literal(b, C))
        es_no_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
        def corta():
            b.clear(C['CONT2'])
        si(b, C['FLAG'], corta)
    si(b, C['FLAG'], cuerpo)
    es_no_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    def corta_fuera():
        b.clear(C['CONT2'])
    si(b, C['FLAG'], corta_fuera)


def _no_literal(b, C):
    _igual(b, C, C['SYM'], 256, C['EQ'])
    es_cero(b, C['EQ'], C['F1'], C['TMP'], C['TMP2'])
    si(b, C['EQ'], lambda: b.clear(C['CONT2']))
    si(b, C['F1'], lambda: _copia(b, C))


def _bloque(b, C):
    _leer_bits(b, C, 1, C['BFINAL'])
    _leer_bits(b, C, 2, C['BTYPE'])
    _igual(b, C, C['BTYPE'], 0, C['FLAG'])
    si(b, C['FLAG'], lambda: _paso_almacenado(b, C, C['SRC'], C['DST']))
    b.clear(C['COMPRIMIDO'])
    _igual(b, C, C['BTYPE'], 1, C['FLAG'])

    def fijo():
        _tabla_fija(b, C)
        poner(b, C['COMPRIMIDO'], 1)
    si(b, C['FLAG'], fijo)
    _igual(b, C, C['BTYPE'], 2, C['FLAG'])

    def dinamico():
        _tabla_dinamica(b, C)
        poner(b, C['COMPRIMIDO'], 1)
    si(b, C['FLAG'], dinamico)
    # BTYPE=3 es reservado/inválido: abortar en vez de leer bloques sin fin.
    _igual(b, C, C['BTYPE'], 3, C['FLAG'])

    def reservado():
        poner(b, C['ABORTA'], 1, C['TMP'])
    si(b, C['FLAG'], reservado)
    si(b, C['COMPRIMIDO'], lambda: _bloque_comprimido(b, C))


def _indice_con_offset(b, C, cell, off_cell):
    b.clear(C[cell])
    b.clear(C['TMP'])
    b.copy(off_cell, C[cell], C['TMP'])


# Cabeceras zlib válidas sin diccionario: método 8 con ventana de 256 bytes a
# 32 KiB y (CMF * 256 + FLG) múltiplo de 31.
CABECERAS_ZLIB = tuple(
    (n0, tuple(n1 for n1 in range(256)
               if not n1 & 0x20 and (n0 * 256 + n1) % 31 == 0))
    for n0 in range(0x78, 0, -0x10))


def _detectar_zlib(b, C, src, src_off=None):
    _leer_cab = C.get('SRC_LEER')
    def lee_cab(cell, add):
        b.clear(cell)
        _tomar_entrada(b, C, C['EI_OK'])
        def lee():
            if src_off is None:
                b.clear(C['IDX2'])
                if add:
                    b.add(C['IDX2'], add)
            else:
                _indice_con_offset(b, C, 'IDX2', src_off)
                if add:
                    b.add(C['IDX2'], 1)
            if _leer_cab is not None:
                _leer_cab(b, C, C['IDX2'], cell)
            else:
                _leer_dinamico(b, C, src, C['IDX2'], cell)
                if C.get('SRC_RESTA'):
                    _quita_sesgo(b, C, cell)
        _si_val(b, C, C['EI_OK'], lee)
    lee_cab(C['H0'], 0)
    lee_cab(C['H1'], 1)
    poner(b, C['F1'], 0)
    for n0, n1s in CABECERAS_ZLIB:
        _igual(b, C, C['H0'], n0, C['FLAG'])

        def comprueba(n1s=n1s):
            for v in n1s:
                _igual(b, C, C['H1'], v, C['EQ'])
                si(b, C['EQ'], lambda: poner(b, C['F1'], 1))
        si(b, C['FLAG'], comprueba)

    def pone():
        if src_off is None:
            poner(b, C['SRCPOS'], 2)
        else:
            _indice_con_offset(b, C, 'SRCPOS', src_off)
            b.add(C['SRCPOS'], 2)
    si(b, C['F1'], pone)


NOMBRES_ESTADO = [
    'SRCPOS', 'DSTPOS', 'CUR', 'NBITS', 'BIT', 'TMP', 'TMP2', 'TMP3',
    'L0', 'L1', 'L2', 'L3', 'FLAG', 'LESS', 'GE', 'F1', 'F2', 'F3',
    'SEGUIR', 'FOUND', 'EQ', 'CONT', 'CONT2', 'BFINAL', 'BTYPE', 'VAL',
    'D', 'IDX', 'CNT', 'LEN', 'RANK', 'SYM', 'LIM', 'POS', 'NUM', 'L',
    'I', 'J', 'PREV', 'HLIT', 'HDIST', 'HCLEN', 'NLIT', 'NDIST', 'TOTAL',
    'LARGO', 'DIST', 'BASEL', 'EXTRAL', 'BASED', 'EXTRAD', 'SRCIDX',
    'BYTE', 'P', 'DOS', 'IDX2', 'H0', 'H1', 'NCONT', 'CERO', 'BITI', 'DV',
    'CONST', 'KLEN', 'COMPRIMIDO', 'REPVAL', 'REPBITS', 'REPBASE', 'ISREP',
    # Tarjetas de robustez: tope de entrada/salida y bandera de aborto.
    'RESTA_IN', 'RESTA_OUT', 'ABORTA', 'LIM_IN', 'LIM_OUT',
    'TOMA_OK', 'EI_OK', 'EO_OK',
]

ARRAYS_ESTADO = {
    'ORDEN': (120, 19),
    'LEN_CL': (140, 19),
    'CNT_CL': (160, 8),
    'SIM_CL': (170, 32),
    'LC': (210, 320),
    'LEN_LL': (540, 288),
    'CNT_LL': (830, 16),
    'SIM_LL': (850, 288),
    'LEN_D': (1150, 32),
    'CNT_D': (1185, 16),
    'SIM_D': (1210, 32),
}


def _preparar_estado(b, src, dst, work):
    C = {}
    for i, nombre in enumerate(NOMBRES_ESTADO):
        C[nombre] = work + i
    for nombre, (base, tam) in ARRAYS_ESTADO.items():
        C[nombre] = work + base
    C['SRC'] = src
    C['DST'] = dst
    C['CORREDOR'] = work + DESPLAZAMIENTO_CORREDOR
    return C


def _si_val(b, C, cond, body):
    """Ejecuta body si cond != 0 sin destruir cond (usa FLAG)."""
    b.clear(C['FLAG'])
    b.clear(C['TMP'])
    b.copy(cond, C['FLAG'], C['TMP'])
    si(b, C['FLAG'], body)


def _si_no_val(b, C, cond, body):
    """Ejecuta body si cond == 0 sin destruir cond."""
    es_cero(b, cond, C['FLAG'], C['TMP'], C['TMP2'])
    si(b, C['FLAG'], body)


def _tomar_entrada(b, C, out):
    """out = 1 y RESTA_IN-- si queda entrada; si no out=0 y ABORTA=1."""
    b.clear(out)
    es_no_cero(b, C['RESTA_IN'], C['TOMA_OK'], C['TMP'], C['TMP2'])
    def hay():
        b.sub(C['RESTA_IN'], 1)
        poner(b, out, 1, C['TMP'])
    si(b, C['TOMA_OK'], hay)
    es_cero(b, out, C['TOMA_OK'], C['TMP'], C['TMP2'])
    def agota():
        poner(b, C['ABORTA'], 1, C['TMP'])
    si(b, C['TOMA_OK'], agota)


def _tomar_salida(b, C, out):
    """out = 1 y RESTA_OUT-- si queda cupo; si no out=0 y ABORTA=1."""
    b.clear(out)
    es_no_cero(b, C['RESTA_OUT'], C['TOMA_OK'], C['TMP'], C['TMP2'])
    def hay():
        b.sub(C['RESTA_OUT'], 1)
        poner(b, out, 1, C['TMP'])
    si(b, C['TOMA_OK'], hay)
    es_cero(b, out, C['TOMA_OK'], C['TMP'], C['TMP2'])
    def agota():
        poner(b, C['ABORTA'], 1, C['TMP'])
    si(b, C['TOMA_OK'], agota)


def _escribir_salida(b, C, val_cell):
    """Escribe val_cell en dst[DSTPOS] si hay cupo; si no ABORTA=1."""
    _tomar_salida(b, C, C['EO_OK'])
    def escribe():
        _escribir_dinamico(b, C, C['DST'], C['DSTPOS'], val_cell)
        b.add(C['DSTPOS'], 1)
    si(b, C['EO_OK'], escribe)


def emitir_inflate(b, src, src_len, dst, out_len, work, src_off=None, dst_off=None,
                   src_resta=False, limite_entrada=None, limite_salida=None,
                   max_entrada=None, max_salida=None, src_leer=None,
                   vacia=None):
    """Emite en b el descompresor. Ver el docstring del módulo.

    Con `src_off` (celda con desplazamiento) el flujo empieza en
    `src[src_off + i]`; con `dst_off` la salida empieza en `dst[dst_off + i]`
    y `out_len` recibe el índice final (dst_off + bytes producidos).
    Con `src_resta` cada byte leído de `src` se decrementa (entrada +1).
    Con `src_leer` (callback `(b, C, idx_cell, out_cell)`) la lectura del
    flujo comprimido se delega al llamante: permite streaming por ventanas
    (BFRANG) de streams mayores que la ventana sin cargar todo el PDF.

    Con `vacia` (callback `(celda)`), cuando el cupo de salida se acaba se
    llama con la posición de salida: ha de llevarse lo que haya, dejar al
    principio del destino los 32768 últimos octetos y poner en la celda 32768.

    `limite_entrada`/`limite_salida` son celdas con el máximo de bytes que se
    pueden leer del origen y escribir en el destino (relativo a src_off /
    dst_off).  Si se omiten se usan `max_entrada`/`max_salida` o las tarjetas
    por defecto.  Al agotar cualquiera de los dos, o ante un flujo que no
    termina, se pone ABORTA=1 y se sale limpiamente sin escribir fuera del
    cupo.
    """
    C = _preparar_estado(b, src, dst, work)
    C['SRC_RESTA'] = src_resta
    C['SRC_LEER'] = src_leer
    C['VACIA'] = vacia
    for i in range(TAMANO_ESTADO):
        b.clear(work + i)
    b.clear(work + DESPLAZAMIENTO_CORREDOR - 1)
    b.clear(C['ABORTA'])
    if limite_entrada is not None:
        b.clear(C['TMP'])
        b.copy(limite_entrada, C['RESTA_IN'], C['TMP'])
    else:
        poner(b, C['RESTA_IN'],
              tarjetas.LIMITE_FLATE_ENTRADA if max_entrada is None else int(max_entrada),
              C['TMP'])
    if limite_salida is not None:
        b.clear(C['TMP'])
        b.copy(limite_salida, C['RESTA_OUT'], C['TMP'])
    else:
        poner(b, C['RESTA_OUT'],
              tarjetas.LIMITE_FLATE_SALIDA if max_salida is None else int(max_salida),
              C['TMP'])
    poner(b, C['DOS'], 2)
    if src_off is None:
        poner(b, C['SRCPOS'], 0)
    else:
        _indice_con_offset(b, C, 'SRCPOS', src_off)
    b.clear(C['NBITS'])
    b.clear(C['CUR'])
    _detectar_zlib(b, C, src, src_off)
    if dst_off is None:
        b.clear(C['DSTPOS'])
    else:
        _indice_con_offset(b, C, 'DSTPOS', dst_off)
    poner(b, C['CONT'], 1)
    # Si la cabecera ya agotó la entrada (stream vacío/mentido), no arrancar.
    es_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    def bucle_bloques():
        b.while_(C['CONT'], lambda: _paso_bloque(b, C))
    si(b, C['FLAG'], bucle_bloques)
    b.clear(out_len)
    b.clear(C['TMP'])
    b.copy(C['DSTPOS'], out_len, C['TMP'])
    b.clear(C['DSTPOS'])


def _paso_bloque(b, C):
    es_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
    def cuerpo():
        _bloque(b, C)
        es_no_cero(b, C['BFINAL'], C['FLAG'], C['TMP'], C['TMP2'])
        si(b, C['FLAG'], lambda: b.clear(C['CONT']))
        es_no_cero(b, C['ABORTA'], C['FLAG'], C['TMP'], C['TMP2'])
        si(b, C['FLAG'], lambda: b.clear(C['CONT']))
    si(b, C['FLAG'], cuerpo)
