"""Aritmética en Brainfuck estándar, con los operandos en cualquier sitio.

Cada operación es una plantilla: copia los operandos a un marco de celdas
seguidas, calcula allí, escribe el resultado y deja el marco a cero.  Da lo
mismo en cualquier intérprete con celdas de 64 bits que envuelvan (despacio:
el coste depende de los valores).  `c/bf2c.c` lleva las mismas plantillas y
solo baja una a una operación de C si coincide entera, orden por orden.

Notación: un dígito va a esa celda del marco; A, B y C, a los operandos;
`=n` no escribe nada: dice que el puntero está ya en la celda n (hace falta
tras un bucle que acaba en otra celda).  Lo demás son órdenes tal cual.
"""


def _copia(de, a, aux):
    """a += de, conservando `de`; aux a cero al entrar y al salir."""
    return '%s[-%s+%s+%s]%s[-%s+%s]' % (de, a, aux, de, aux, de, aux)


def _limpia(n):
    return ''.join('%d[-]' % i for i in range(n))


def _saca(de, a):
    return '%s[-]%s[-%s+%s]' % (a, de, a, de)


# x=0 y=1, 2 y 3 a cero: x = x < y, y = 0
_MENOR = '0[->>+<[->-]>[-<<[-]>>>]<<<]=0>[[-]<+>]<'
# n=0 d=1, 2..6 a cero: q=6 cociente, r=5 resto, n=0, d-=r; con d>0
_DIVIDE = '0[->->+>>>+<<<<[>->]>[->>>[-<<<<+>>>>]>+<<]<<<<]=0'
# si d=1 es cero, n=0
_SIN_DIVISOR = '2+1[>-]>[<<[-]>>->]=3'


def _pot2(k):
    """celda 1 = 2**k; 1 y 2 a cero al entrar"""
    return '1+' + '1[-2++1]2[-1+2]' * k


# C = A - B
RESTA = (_limpia(3) + _copia('A', '0', '2') + _copia('B', '1', '2')
         + 'C[-]0[-C+0]1[-C-1]')
# C -= B
QUITA = _limpia(2) + _copia('B', '0', '1') + '0[-C-0]'
# C = A < B
MENOR = (_limpia(4) + _copia('A', '0', '2') + _copia('B', '1', '2') + _MENOR
         + _saca('0', 'C'))
# C = A / B, o 0 si B es 0
DIVIDE = (_limpia(7) + _copia('A', '0', '2') + _copia('B', '1', '2')
          + _SIN_DIVISOR + _DIVIDE + '1[-]5[-]' + _saca('6', 'C'))
# C = (A * B mod 2**64) / 65536
MUL_Q16 = (_limpia(7) + _copia('A', '0', '2') + _copia('B', '1', '2')
           + '0[-1[-2+3+1]3[-1+3]0]1[-]2[-0+2]' + _pot2(16) + _DIVIDE
           + '1[-]5[-]' + _saca('6', 'C'))


def _iguales(b):
    """celda 4 = 0 si A y b son iguales, 1 si no; nada baja de cero"""
    return ('A[-0+6+2+A]2[-A+2]' + b + _MENOR + '0[-4+0]5[-0+5]6[-1+6]'
            + _MENOR + '0[-4+0]')


# C = A == B
IGUAL = (_limpia(7) + _iguales('B[-1+5+2+B]2[-B+2]') + 'C[-]+4[-C-4]')


def igual_k(k):
    """C = A == k"""
    return (_limpia(7) + _iguales('3' + '+' * k + '3[-1+5+3]') + 'C[-]+4[-C-4]')


def baja(k):
    """B = A >> k, C = A % 2**k"""
    return (_limpia(7) + _copia('A', '0', '2') + _pot2(k) + _DIVIDE + '1[-]'
            + _saca('6', 'B') + _saca('5', 'C'))


def sube(k):
    """B = A << k"""
    return (_limpia(2) + _copia('A', '0', '1') + '0[-1++0]1[-0+1]' * k
            + _saca('0', 'B'))


# Accesos indexados (núcleos de `puro.py`).  Aquí las cifras son celdas de la
# arena T0 D0 T1 D1 ...: 0 es T0, justo antes de la base; 2 es T1.  El carril T
# entero, desde T-1, tiene que estar a cero, y a cero se queda.
_LEE = '0[-[->>+<<]+>>]>[-<+>>+<]>[-<+>]<<<<[->>[-<<+>>]<<<<]>>=0'
_ESCRIBE = '0[->>[->>+<<]<<[->>+<<]+>>]>[-]>[-<+>]<<<<[-<<]>>=0'
# B = arena[A]
LEE = _copia('A', '0', '2') + _LEE + _saca('0', 'B')
# arena[A] = B
ESCRIBE = _copia('A', '0', '2') + _copia('B', '2', '4') + _ESCRIBE


def acceso(escribir, pos, base, idx, otro, mueve, sent=1):
    """Órdenes de LEE o ESCRIBE y posición final del puntero.

    El elemento i está en base + 2 * sent * i; con sent = -1 todo va en espejo."""
    t0 = base - sent
    for x in (idx, otro):
        assert (x - t0) * sent not in (-2, 0, 2, 4), 'operando en las celdas de trabajo'
    return escribe(ESCRIBE if escribir else LEE, pos, t0, (idx, otro), mueve,
                   marco_libre=False, sent=sent,
                   evita=((min(t0 - 2 * sent, t0 + 4 * sent),
                           max(t0 - 2 * sent, t0 + 4 * sent)),))


def plantilla(tipo, a, b, c):
    """Plantilla del tipo de `indice._emitir_arit` para esos operandos."""
    if tipo == 1:
        return QUITA if a == c and b != c else RESTA
    if 10 < tipo <= 26:
        assert b != c
        return baja(tipo - 10)
    if 40 < tipo <= 56:
        return sube(tipo - 40)
    return {2: MENOR, 3: MUL_Q16, 4: DIVIDE, 5: IGUAL}[tipo]


def escribe(texto, pos, marco, ops, mueve, marco_libre=True, sent=1,
            evita=()):
    """Órdenes de la plantilla y posición final del puntero.

    `pos` y `marco` son posiciones de la cinta, `ops` las de A, B y C y
    `mueve(de, a, evita)` da el texto que lleva el puntero de `de` a `a`."""
    out = []
    sitio = {str(i): marco + sent * i for i in range(10)}
    sitio.update(zip('ABC', ops))
    for x in ops:
        assert not marco_libre or not marco <= x < marco + 7, (
            'operando dentro del marco')
    i, d = 0, 0
    while i < len(texto):
        ch = texto[i]
        i += 1
        if ch in sitio:
            d += sitio[ch] - pos
            pos = sitio[ch]
        elif ch == '=':
            pos = sitio[texto[i]]
            i += 1
        elif ch in '<>':
            k = sent if ch == '>' else -sent
            d += k
            pos += k
        else:
            if d:
                # hasta la primera orden las celdas de trabajo están a cero
                out.append(mueve(pos - d, pos, evita if out else ()))
                d = 0
            out.append(ch)
    if d:
        out.append(mueve(pos - d, pos, evita))
    return ''.join(out), pos
