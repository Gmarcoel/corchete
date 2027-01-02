"""Fuentes de reserva: contornos para las que el PDF usa sin incrustar.

`fuentes_runtime.py` ya decide qué fuente estándar sustituye a la que falta
(FR_STD: nombre exacto, alias, o familia y estilo por el nombre y /Flags) y qué
glifo toca a cada código (FR_CODE_GID, con /Encoding y /Differences).  Aquí se
ponen los contornos de esa cara en la región de fuentes, la primera vez que hace
falta, y se deja todo como si fuera un TrueType incrustado: desde ahí la dibuja
el mismo lector de `glyf`.  Los avances siguen siendo los del PDF o los AFM.

Los contornos salen de `fuentes_reserva_datos.py` (procedencia y licencia, en
licencia-fuentes.txt).  En el programa van de siete en siete octetos por
celda y se reparten al cargar la cara: a octeto por celda serían siete veces más
instrucciones.  Quien pide Times a secas quiere la Times de siempre, y quien pide
Times New Roman, la otra: las separa FR_CLAS.
"""
import base64
import struct
import zlib

import fuentes_estandar as _fe
import fuentes_reserva_datos as _datos

JUNTOS = 7                      # octetos por celda en el programa
UPM = 2048
# de FR_STD (posición en NOMBRES_ESTANDAR más 1) a cara
_ORDEN = [f + '-' + e for f in ('Mono', 'Sans', 'Serif')
          for e in ('Regular', 'Bold', 'Italic', 'BoldItalic')]
_DETRAS = ['ZapfDingbats', 'Symbol'] + ['Times-' + e for e in (
    'Regular', 'Bold', 'Italic', 'BoldItalic')]     # detrás de la tabla común
CARA_DE = {i + 1: i for i in range(12)}
CARA_DE[13] = 14
CARA_DE[14] = 13
CLASICA = {i + 9: i + 15 for i in range(4)}     # Times a secas, con FR_CLAS
PAGINAS = (0, 1, 2, 3, 4, 0x20, 0x21, 0x22, 0x25, 0xf0, 0xfb)


# Las fuentes de Windows de siempre comparten también los glifos que van detrás de
# los 258 del orden Macintosh: (primero, último, Unicode del primero)
ORDEN_WGL = (
    (258, 261, 0x102), (262, 264, 0x10e), (265, 268, 0x118),
    (269, 270, 0x139), (271, 274, 0x13d), (275, 276, 0x143),
    (277, 278, 0x147), (279, 280, 0x150), (281, 282, 0x154),
    (283, 286, 0x158), (287, 290, 0x162), (291, 294, 0x16e),
    (295, 298, 0x179), (299, 299, 0x393), (300, 300, 0x398),
    (301, 301, 0x3a6), (302, 302, 0x3b1), (303, 304, 0x3b4),
    (305, 306, 0x3c3), (307, 307, 0x3c6), (308, 308, 0x2017),
    (309, 309, 0x203c), (310, 310, 0x207f), (311, 311, 0x20a7),
    (312, 317, 0x2190), (318, 318, 0x21a8), (319, 319, 0x221f),
    (320, 320, 0x2229), (321, 321, 0x2261), (322, 322, 0x2302),
    (323, 323, 0x2310), (324, 325, 0x2320), (326, 326, 0x2500),
    (327, 327, 0x2502), (328, 328, 0x250c), (329, 329, 0x2510),
    (330, 330, 0x2514), (331, 331, 0x2518), (332, 332, 0x251c),
    (333, 333, 0x2524), (334, 334, 0x252c), (335, 335, 0x2534),
    (336, 336, 0x253c), (337, 365, 0x2550), (366, 366, 0x2580),
    (367, 367, 0x2584), (368, 368, 0x2588), (369, 369, 0x258c),
    (370, 373, 0x2590), (374, 374, 0x25a0), (375, 375, 0x25ac),
    (376, 376, 0x25b2), (377, 377, 0x25ba), (378, 378, 0x25bc),
    (379, 379, 0x25c4), (380, 380, 0x25cb), (381, 382, 0x25d8),
    (383, 385, 0x263a), (386, 386, 0x2640), (387, 387, 0x2642),
    (388, 388, 0x2660), (389, 389, 0x2663), (390, 391, 0x2665),
    (392, 393, 0x266a), (394, 395, 0x132), (396, 396, 0x149),
    (397, 398, 0x2032), (399, 399, 0x2105), (400, 400, 0x2113),
    (401, 401, 0x25a1), (402, 403, 0x25aa), (404, 404, 0x25cf),
    (405, 405, 0x25e6), (406, 407, 0x100), (408, 411, 0x108),
    (412, 417, 0x112), (418, 419, 0x11c), (420, 435, 0x120),
    (436, 440, 0x134), (441, 442, 0x13b), (443, 444, 0x145),
    (445, 450, 0x14a), (451, 452, 0x156), (453, 454, 0x15c),
    (455, 462, 0x166), (463, 468, 0x172), (469, 469, 0x17f),
    (470, 475, 0x1fa), (476, 476, 0x387), (477, 482, 0x1e80),
    (483, 484, 0x1ef2), (485, 485, 0x201b), (486, 486, 0x203e),
    (487, 487, 0x20a4), (488, 488, 0x212e), (489, 492, 0x215b),
    (495, 497, 0x384), (498, 500, 0x388), (501, 501, 0x38c),
    (502, 506, 0x38e), (507, 510, 0x394), (511, 519, 0x399),
    (520, 522, 0x3a3), (523, 532, 0x3a7), (533, 534, 0x3b2),
    (535, 544, 0x3b6), (545, 546, 0x3c1), (547, 547, 0x3c5),
    (548, 555, 0x3c7), (556, 567, 0x401), (568, 633, 0x40e),
    (634, 645, 0x451), (646, 647, 0x45e), (648, 649, 0x490),
    (650, 650, 0x2015), (651, 651, 0x2116), (652, 652, 0x3c0),
)


def _comun():
    """Unicode -> glifo por páginas de 256, y los glifos por su número habitual"""
    from fuentes_runtime import _ORDEN_MAC
    de = {}
    for i, g in enumerate(_fe.GLIFOS):
        u = _fe.nombre_glifo_a_unicode(g)
        if u and len(u) == 1:
            de.setdefault(ord(u), i + 1)
    for i, c in enumerate(_datos.EXTRA):
        de[c] = len(_fe.GLIFOS) + 1 + i
    for otro, este in ((0xa0, 0x20), (0xad, 0x2d), (0x2010, 0x2d),
                       (0x2011, 0x2d), (0x2015, 0x2014), (0x2126, 0x3a9),
                       (0x2206, 0x394), (0xb5, 0x3bc), (0x2215, 0x2044),
                       (0x2219, 0xb7)):
        if este in de:
            de.setdefault(otro, de[este])
        elif otro in de:
            de[este] = de[otro]
    uni = b''.join(struct.pack('>H', de.get(p * 256 + k, 0))
                   for p in PAGINAS for k in range(256))
    mac = [de[k + 29] if n == 'ascii' else _fe.GID.get(n, 0)
           for k, n in enumerate(_ORDEN_MAC)]
    mac += [0] * (ORDEN_WGL[-1][1] + 1 - len(mac))
    for a, b, u in ORDEN_WGL:
        mac[a:b + 1] = [de.get(u + k, 0) for k in range(b + 1 - a)]
    return uni + struct.pack('>%dH' % len(mac), *mac), len(mac)


COMUN, N_MAC = _comun()
_CARAS = [zlib.decompress(base64.b85decode(_datos.CARAS[n]))
          for n in _ORDEN + _DETRAS]
BLOQUES = _CARAS[:12] + [COMUN] + _CARAS[12:]
# marcas de bloque ya puesto, los bloques y el sitio de los empaquetados
SITIO, _p = [], len(BLOQUES) + 2
for _x in BLOQUES:
    SITIO.append(_p)
    _p += len(_x)
PAQ = _p
CELDAS = PAQ + max(-(-len(x) // JUNTOS) for x in BLOQUES) + 2


def _constante(v):
    """Programa que deja v en la celda, con la de su derecha de paso"""
    d = []
    while v:
        r = v % 8
        if r > 4:
            r -= 8
        d.append(r)
        v = (v - r) // 8
    d.reverse()

    def suma(n):
        return '+' * n if n > 0 else '-' * -n
    s, fuera = '[-]>[-]', True
    if len(d) % 2:
        s, fuera = s + '<', False
    for i, r in enumerate(d):
        if i:
            s += '[-<++++++++>]<' if fuera else '[->++++++++<]>'
            fuera = not fuera
        s += suma(r)
    return s + ('<' if fuera else '')


def _poner(e, res, k):
    """Bloque k a su sitio, si no está ya.  Usa W0 a W7."""
    import inflate
    b, L = e.b, e.L
    n, dst, v, q, r, i, j, hay = (L['W%d' % x] for x in range(8))
    blob = BLOQUES[k]
    e.clear(hay)
    b.copy(res + k, hay, L['COR_TMP'])

    def pone():
        palabras = [int.from_bytes(blob[x:x + JUNTOS], 'little')
                    for x in range(0, len(blob), JUNTOS)]
        for x, w in enumerate(palabras):
            b.at(res + PAQ + x)
            b.emit(_constante(w))
        e.set(res + k, 1)
        e.set(n, len(palabras))
        e.set(dst, SITIO[k])
        e.clear(i)

        def palabra():
            e.clear(v)
            inflate.leer_dinamico(b, res + PAQ, i, v, L['COR_TMP'])
            e.set(j, JUNTOS)

            def octeto():
                e.partir(v, 8, q, r)
                inflate.escribir_dinamico(b, res, dst, r, L['COR_TMP'])
                e.clear(v)
                e.move(q, v)
                e.add(dst, 1)
                e.sub(j, 1)
            b.while_(j, octeto)
            e.add(i, 1)
            e.sub(n, 1)
        b.while_(n, palabra)
        for x in (dst, v, q, r, i):
            e.clear(x)
    e.if_zero(hay, pone)
    e.clear(hay)


def emitir_elegir(e, fr, res, buf):
    """Deja lista la cara de FR_STD (FU_LISTA y FU_RES), si la hay."""
    L = e.L
    es = L['W8']
    for k in sorted({*CARA_DE.values(), *CLASICA.values()}):
        def pon(k=k):
            _poner(e, res, k)
            e.set(L['FB_BASE'], res + SITIO[k] - buf)
            e.set(L['FB_LEN'], len(BLOQUES[k]))
            e.set(L['FU_RES'], 1)
        for std, c in CARA_DE.items():
            if c == k:
                e.igual_const(fr.st['FR_STD'], std, L['W9'])
                e.if_nonzero(L['W9'], lambda: e.set(es, 1))
                if std in CLASICA:
                    e.if_nonzero(fr.st['FR_CLAS'], lambda: e.clear(es))
        for std, c in CLASICA.items():
            if c == k:
                e.igual_const(fr.st['FR_STD'], std, L['W9'])
                e.if_nonzero(L['W9'], lambda: e.if_nonzero(
                    fr.st['FR_CLAS'], lambda: e.set(es, 1)))
        e.if_nonzero(es, pon)
        e.clear(es)

    def como_truetype():
        _poner(e, res, 12)
        for n in ('ES_CFF', 'ES_T1', 'LOCA_FMT', 'MP_LEN', 'T_HMTX', 'T_CMAP',
                  'T_CFF', 'CFF_CS_N'):
            e.clear(L[n])
        for n, v in (('UPM', UPM), ('NUM_GID', _datos.GLIFOS),
                     ('T_LOCA', 2 * _datos.GLIFOS),
                     ('T_GLYF', 4 * _datos.GLIFOS + 2), ('T_HEAD', 1),
                     ('FU_LISTA', 1)):
            e.set(L[n], v)
    e.if_nonzero(L['FU_RES'], como_truetype)


def _lee_comun(e, res, pos, out):
    """out = los dos octetos de la tabla común en la posición 2 * pos"""
    import inflate
    b, L = e.b, e.L
    e.add_cell(pos, pos)
    e.add(pos, SITIO[12])
    e.clear(out)
    inflate.leer_dinamico(b, res, pos, out, L['COR_TMP'])
    e.mul256(out)
    e.add(pos, 1)
    inflate.leer_dinamico(b, res, pos, L['H136'], L['COR_TMP'])
    e.add_cell(out, L['H136'])
    e.clear(L['H136'])


def emitir_gid(e, fr, cod, gid, res):
    """gid = glifo de la cara para el código o, en las Type0, el Unicode.

    Sin /ToUnicode, el CID de una Identity-H es el número de glifo de la fuente
    que falta: los 258 primeros suelen ir en el orden Macintosh, y los que
    siguen, en el de ORDEN_WGL.
    """
    import fuentes_bf as fbf
    import inflate
    from fuentes_runtime import FR_CODE_GID
    b, L, t = e.b, e.L, fr.trt._a
    idx, uni, hi, es = L['H130'], L['H131'], L['H132'], L['H133']
    e.clear(gid)
    e.clear(uni)
    fbf._pon(e, t('UNI'), uni)

    def por_codigo():
        fbf._pon(e, cod, idx)
        inflate.leer_dinamico(b, FR_CODE_GID, idx, gid, L['COR_TMP'])
        e.if_zero(uni, lambda: fbf._pon(e, t('GLYPH'), uni))

    def por_cid():
        def sin_unicode():
            e.igual_const(t('CODE_LEN'), 1, es)
            e.if_nonzero(es, lambda: fbf._pon(e, t('CODE'), uni))

            def orden_mac():
                fbf._pon(e, cod, idx)
                e.set(hi, N_MAC)
                e.lt(idx, hi, es)

                def dentro():
                    e.add(idx, 256 * len(PAGINAS))
                    _lee_comun(e, res, idx, gid)
                e.if_nonzero(es, dentro)
            e.igual_const(t('CMAP_IDENT'), 1, hi)
            e.if_nonzero(hi, orden_mac)
            e.igual_const(t('CMAP_IDENT'), 2, es)
            e.if_nonzero(es, lambda: fbf._pon(e, t('CODE'), uni))
        e.if_zero(uni, sin_unicode)
    e.if_zero(fr.st['FR_CODE2'], por_codigo)
    e.if_nonzero(fr.st['FR_CODE2'], por_cid)

    def por_unicode():
        e.partir(uni, 8, hi, idx)
        for k, p in enumerate(PAGINAS):
            e.igual_const(hi, p, es)

            def esta(k=k):
                e.add(idx, 256 * k)
                _lee_comun(e, res, idx, gid)
                e.clear(hi)
                e.add(hi, 1 << 20)
            e.if_nonzero(es, esta)
    e.if_zero(gid, por_unicode)
    for x in (idx, uni, hi, es):
        e.clear(x)


def emitir_ancho(e, res, gid, buf, out):
    """out = avance del glifo en su cara, en 1/65536 de em (por UPM 2048)"""
    import fuentes_bf as fbf
    L = e.L
    fbf._pon(e, gid, L['H130'])
    e.add_cell(L['H130'], L['H130'])
    fbf.leer_u16(e, L['H130'], out)
    for _ in range(5):
        e.add_cell(out, out)
    e.clear(L['H130'])
