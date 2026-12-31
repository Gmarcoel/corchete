"""Escribe cmaps_datos.py con los CMap predefinidos de los PDF.

    python3 cmaps_extrae.py DIRECTORIO

DIRECTORIO tiene los .bcmap de pdfjs-dist, que son los de Adobe (cmap-resources)
en binario.  De cada uno se guarda en qué se diferencia del que más se le parece
de los anteriores: los -V, los UCS2 y los de otra edición son casi iguales.
"""
import base64
import os
import sys
import textwrap
import zlib

from cmaps import NOMBRES, indice_de


def lee(ruta, nombre):
    """(padre, [(octetos, desde, hasta, CID del primero)])"""
    with open(os.path.join(ruta, nombre + '.bcmap'), 'rb') as f:
        d = f.read()
    p, usa, rangos = 1, None, []

    def num():
        nonlocal p
        r = 0
        while True:
            x = d[p]
            p += 1
            r = r << 7 | x & 127
            if x < 128:
                return r

    def codigo(n):
        nonlocal p
        r = int.from_bytes(d[p:p + n], 'big')
        p += n
        return r

    while p < len(d):
        x = d[p]
        p += 1
        tipo, seguidos, n = x >> 5, x & 16, (x & 15) + 1
        if tipo == 7:
            t = ''.join(chr(num()) for _ in range(num()))
            if x & 31:
                usa = t
            continue
        a = z = c = 0
        for i in range(num()):
            if tipo == 2:
                if i:
                    a += 1 + (0 if seguidos else num())
                    s = num()
                    c += 1 + (~(s >> 1) if s & 1 else s >> 1)
                else:
                    a, c = codigo(n), num()
                rangos.append((n, a, a, c))
                continue
            if i:
                a = z + 1 + (0 if seguidos and tipo == 3 else num())
            else:
                a = codigo(n)
            z = a + num()
            if tipo:                # 0, los octetos de cada código
                c = num()
            if tipo == 3:           # 1, los que no tienen letra
                rangos.append((n, a, z, c))
    return usa, rangos


def mapa(ruta, nombre):
    usa, rangos = lee(ruta, nombre)
    m = mapa(ruta, usa) if usa else {}
    for n, a, z, c in rangos:
        for x in range(a, z + 1):
            m[indice_de(n, x)] = c + x - a
    return m


def diferencias(m, padre):
    """Tramos (desde, cuántos, CID del primero; 0 si se borran)"""
    r = []
    for i in sorted(set(m) | set(padre)):
        c = m.get(i, 0)
        if c == padre.get(i, 0):
            continue
        if r and i == r[-1][0] + r[-1][1] and (
                c == r[-1][2] + r[-1][1] if r[-1][2] and c else not (r[-1][2] or c)):
            r[-1][1] += 1
        else:
            r.append([i, 1, c])
    return r


def numero(n):
    o = bytearray()
    while n > 127:
        o.append(n & 127 | 128)
        n >>= 7
    o.append(n)
    return bytes(o)


def empaqueta(tramos):
    o, fin, sig = b'', 0, 0
    for i, n, c in tramos:
        o += numero((i - fin) * 4 + 2 * (not c) + (n > 1))
        if n > 1:
            o += numero(n - 2)
        if c:
            o += numero(2 * (c - sig) if c >= sig else 2 * (sig - c) - 1)
            sig = c + n
        fin = i + n
    return o


def main(ruta):
    hechos, salida = {}, []
    for n in NOMBRES:
        m = mapa(ruta, n)
        mejor = min(((padre, diferencias(m, q)) for padre, q in
                     [(None, {})] + list(hechos.items())),
                    key=lambda x: len(empaqueta(x[1])))
        hechos[n] = m
        paq = empaqueta(mejor[1])
        texto = base64.b85encode(zlib.compress(paq, 9)).decode()
        print(n, mejor[0], len(mejor[1]), len(paq), hex(max(m)))
        salida.append('    %r: (%r, %d, %d,\n%s),\n' % (
            n, mejor[0], len(mejor[1]), max(m),
            '\n'.join('        %r' % x for x in textwrap.wrap(texto, 68))))
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           'cmaps_datos.py'), 'w') as f:
        f.write('"""CMap predefinidos de Adobe (ver licencia-cmaps.txt).  Lo escribe'
                ' cmaps_extrae.py.\n\n'
                'nombre: (al que se parece, tramos distintos, último índice, los'
                ' tramos)"""\n\nCMAPS = {\n' + ''.join(salida) + '}\n')


if __name__ == '__main__':
    main(sys.argv[1])
