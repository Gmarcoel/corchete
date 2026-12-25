"""fuentes_reserva_extrae.py CARPETA : escribe fuentes_reserva_datos.py

CARPETA es la de los doce TrueType de las fuentes de partida (ver
LICENCIA-fuentes-reserva.txt).  Solo hace falta para rehacer los datos: el
lector se genera con lo que hay guardado.

De cada cara se quedan los contornos, tal cual, de los caracteres de
`caracteres()`, sin las instrucciones de ajuste.  Los glifos van en el orden de
`fuentes_estandar.GLIFOS` (el 0 es el vacío), detrás los demás caracteres y al
final las piezas sueltas de los compuestos; el orden es el mismo en las doce.
"""
import base64
import os
import struct
import sys
import textwrap
import zlib

import fuentes_estandar as fe

CARAS = [f + '-' + e for f in ('Mono', 'Sans', 'Serif')
         for e in ('Regular', 'Bold', 'Italic', 'BoldItalic')]
# variantes de Symbol con el mismo dibujo que otro glifo
IGUALES = {'copyrightsans': 'copyright', 'copyrightserif': 'copyright',
           'registersans': 'registered', 'registerserif': 'registered',
           'trademarksans': 'trademark', 'trademarkserif': 'trademark',
           'similar': 'asciitilde', 'commaaccent': 'cedilla'}


def u16(d, o):
    return struct.unpack('>H', d[o:o + 2])[0]


class Ttf:
    def __init__(self, ruta):
        d = self.d = open(ruta, 'rb').read()
        t = {d[12 + 16 * i:16 + 16 * i]: struct.unpack('>I', d[20 + 16 * i:24 + 16 * i])[0]
             for i in range(u16(d, 4))}
        assert u16(d, t[b'head'] + 18) == 2048
        largo, n = u16(d, t[b'head'] + 50), u16(d, t[b'maxp'] + 4)
        self.glyf, lo = t[b'glyf'], t[b'loca']
        self.loca = [struct.unpack('>I', d[lo + 4 * i:lo + 4 * i + 4])[0]
                     if largo else 2 * u16(d, lo + 2 * i) for i in range(n + 1)]
        nh = u16(d, t[b'hhea'] + 34)
        self.ancho = [u16(d, t[b'hmtx'] + 4 * min(i, nh - 1)) for i in range(n)]
        self.cmap = {}
        c = t[b'cmap']
        for i in range(u16(d, c + 2)):
            p, e, o = struct.unpack('>HHI', d[c + 4 + 8 * i:c + 12 + 8 * i])
            if (p, e) == (3, 1) and u16(d, c + o) == 4:
                self._formato4(c + o)

    def _formato4(self, o):
        d, s = self.d, u16(self.d, o + 6) // 2
        for j in range(s):
            fin, ini, delta, ro = [u16(d, o + 2 * j + k) for k in
                                   (14, 16 + 2 * s, 16 + 4 * s, 16 + 6 * s)]
            for c in range(ini, min(fin, 65534) + 1):
                g = c
                if ro:
                    g = u16(d, o + 16 + 6 * s + 2 * j + ro + 2 * (c - ini))
                    if not g:
                        continue
                g = (g + delta) & 65535
                if g:
                    self.cmap[c] = g

    def glifo(self, i):
        """(octetos sin instrucciones, [(posición, glifo que usa)])"""
        x = self.d[self.glyf + self.loca[i]:self.glyf + self.loca[i + 1]]
        if not x:
            return b'', []
        n = struct.unpack('>h', x[:2])[0]
        p = 10
        if n < 0:
            sal, usa = x[:10], []
            while True:
                f = u16(x, p)
                k = 4 + (4 if f & 1 else 2) + (2 if f & 8 else 4 if f & 64
                                               else 8 if f & 128 else 0)
                usa.append((len(sal) + 2, u16(x, p + 2)))
                sal += struct.pack('>H', f & ~0x100) + x[p + 2:p + k]
                p += k
                if not f & 32:
                    return sal, usa
        p += 2 * n
        puntos = u16(x, p - 2) + 1
        cab = x[:p] + b'\0\0'
        p += 2 + u16(x, p)
        q, k, xs = p, 0, 0
        while k < puntos:
            f, r = x[q], 1
            q += 1
            if f & 8:
                r, q = x[q] + 1, q + 1
            k += r
            xs += r * ((1 if f & 2 else 0 if f & 16 else 2)
                       + (1 if f & 4 else 0 if f & 32 else 2))
        return cab + x[p:q + xs], []


def unicode_de(g):
    u = fe.nombre_glifo_a_unicode(IGUALES.get(g, g))
    return ord(u) if u and len(u) == 1 else None


def caracteres():
    """Los que no tienen nombre en GLIFOS: Latin Extended-A, griego y cirílico"""
    con = {unicode_de(g) for g in fe.GLIFOS}
    return [c for r in ((0x20, 0x7f), (0xa0, 0x180), (0x384, 0x3cf),
                        (0x400, 0x460), (0x490, 0x492)) for c in range(*r)
            if c not in con]


def cara(ttf, extra):
    de = [None] + [ttf.cmap.get(unicode_de(g)) for g in fe.GLIFOS] \
        + [ttf.cmap.get(c) for c in extra]
    base = len(de)
    puesto, piezas, cuerpos = {}, [], []
    for i, g in enumerate(de):
        if g is not None:
            puesto.setdefault(g, i)

    def busca(g):
        if g not in puesto:
            puesto[g] = base + len(piezas)
            piezas.append(g)
        return puesto[g]

    def pon(g):
        x, usa = ttf.glifo(g)
        x = bytearray(x)
        for pos, h in usa:
            x[pos:pos + 2] = struct.pack('>H', busca(h))
        cuerpos.append(bytes(x) + b'\0' * (len(x) % 2))
    for i, g in enumerate(de):
        asc = fe.GID_ASCII[i] if 0 < i <= len(fe.GLIFOS) else 0
        zapf = 0 < i <= len(fe.GLIFOS) and asc == 42 and fe.GLIFOS[i - 1] != 'asterisk'
        if g is not None and puesto[g] == i:
            pon(g)
        elif g is not None or asc and not zapf:
            # repetido, o sin dibujo propio: el del ASCII más parecido
            h = g if g is not None else ttf.cmap[asc]
            de[i] = h
            caja = ttf.d[ttf.glyf + ttf.loca[h] + 2:ttf.glyf + ttf.loca[h] + 10]
            cuerpos.append(b'\xff\xff' + caja + b'\0\2'
                           + struct.pack('>H', busca(h)) + b'\0\0'
                           if ttf.loca[h] < ttf.loca[h + 1] else b'')
        else:
            cuerpos.append(b'')
    k = 0
    while k < len(piezas):
        pon(piezas[k])
        k += 1
    de += piezas
    loca = [0]
    for c in cuerpos:
        loca.append(loca[-1] + len(c))
    assert loca[-1] < 131072
    return ([ttf.ancho[g] if g is not None else 0 for g in de],
            loca, b''.join(cuerpos))


def main(carpeta):
    extra = caracteres()
    out, tam = {}, set()
    for n in CARAS:
        pref, est = n.split('-')
        ruta = [f for f in os.listdir(carpeta) if f.endswith(pref + '-' + est + '.ttf')]
        out[n] = cara(Ttf(os.path.join(carpeta, ruta[0])), extra)
        tam.add(len(out[n][0]))
    n = max(tam)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           'fuentes_reserva_datos.py'), 'w') as f:
        f.write('"""Contornos de las fuentes de reserva.  Lo escribe '
                'fuentes_reserva_extrae.py; no se\nretoca a mano.  Licencia y '
                'procedencia, en LICENCIA-fuentes-reserva.txt.\n\n'
                'Cada cara: anchos (2 octetos por glifo), loca corta y glyf, '
                'en zlib y base 85.\n"""\n')
        f.write('GLIFOS = %d\n# Unicode de los glifos que siguen a los de '
                'fuentes_estandar.GLIFOS\nEXTRA = (\n' % n)
        f.write('\n'.join(textwrap.wrap(', '.join(map(str, extra)), 76,
                                        initial_indent='    ',
                                        subsequent_indent='    ')) + ')\nCARAS = {\n')
        for k, (an, lo, gl) in out.items():
            an, lo = an + [0] * (n - len(an)), lo + [lo[-1]] * (n + 1 - len(lo))
            blob = struct.pack('>%dH' % n, *an) \
                + struct.pack('>%dH' % (n + 1), *(x // 2 for x in lo)) + gl
            t = base64.b85encode(zlib.compress(blob, 9)).decode()
            f.write("    '%s': (\n" % k)
            for i in range(0, len(t), 74):
                f.write("        '%s'\n" % t[i:i + 74])
            f.write('    ),\n')
            print(k, len(blob), len(t))
        f.write('}\n')


if __name__ == '__main__':
    main(sys.argv[1])
