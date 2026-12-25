"""Fuentes de reserva: contornos para las que el PDF usa sin incrustar.

`fuentes_runtime.py` ya decide qué fuente estándar sustituye a la que falta
(FR_STD: nombre exacto, alias, o familia y estilo por el nombre y /Flags) y qué
glifo toca a cada código (FR_CODE_GID, con /Encoding y /Differences).  Aquí se
ponen los contornos de esa cara en la región de fuentes, la primera vez que hace
falta, y se deja todo como si fuera un TrueType incrustado: desde ahí la dibuja
el mismo lector de `glyf`.  Los avances siguen siendo los del PDF o los AFM.

Los contornos salen de `fuentes_reserva_datos.py` (procedencia y licencia, en
LICENCIA-fuentes-reserva.txt).  En el programa van de siete en siete octetos por
celda y se reparten al cargar la cara: a octeto por celda serían siete veces más
instrucciones.  ZapfDingbats no tiene cara; Symbol usa la de Times.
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
CARA_DE = {i + 1: i for i in range(12)}
CARA_DE[13] = _ORDEN.index('Serif-Regular')
PAGINAS = (0, 1, 2, 3, 4, 0x20, 0x21, 0x22, 0x25, 0xf0, 0xfb)


def _comun():
    """Unicode -> glifo por páginas de 256, y los 258 del orden Macintosh"""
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
    return uni + struct.pack('>%dH' % len(mac), *mac), len(mac)


COMUN, N_MAC = _comun()
BLOQUES = [zlib.decompress(base64.b85decode(_datos.CARAS[n])) for n in _ORDEN] \
    + [COMUN]
# marcas de bloque ya puesto, los bloques y el sitio de los empaquetados
SITIO, _p = [], 16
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
    for k in range(12):
        def pon(k=k):
            _poner(e, res, k)
            e.set(L['FB_BASE'], res + SITIO[k] - buf)
            e.set(L['FB_LEN'], len(BLOQUES[k]))
            e.set(L['FU_RES'], 1)
        for std, c in CARA_DE.items():
            if c == k:
                e.igual_const(fr.st['FR_STD'], std, L['W9'])
                e.if_nonzero(L['W9'], lambda: e.set(es, 1))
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
    que falta: los 258 primeros suelen ir en el orden Macintosh.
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
            e.if_nonzero(t('CMAP_IDENT'), orden_mac)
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
