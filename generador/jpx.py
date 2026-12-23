"""JPEG 2000 (``JPXDecode``) en Python puro, sin dependencias.

Cubre el camino habitual de las imágenes PDF: contenedor JP2 (cajas
``jp2h``/``ihdr``/``colr``/``bpcc``/``jp2c``) o codestream J2K crudo
(``FF4F``), cabeceras ``SIZ``/``COD``/``COC``/``QCD``/``QCC`` y decodificación
real de un tile con transformada 5/3 reversible o 9/7 irreversible,
cuantización escalar, MQ/EBCOT (un codeblock con sus tres pasadas), orden de
progresión LRCP/RLCP/RPCL/PCRL/CPRL, precincts, MCT RCT/ICT, desplazamiento
DC y empaquetado de componentes.

API pública:
  - ``decodificar_jpx(datos, decode_parms=None, *, max_pixeles=None)``:
    decodifica un JP2/J2K y devuelve ``ResultadoJPX`` (``.datos`` con las
    muestras entrelazadas en big-endian, ``.pixeles`` alias, ``.ancho``,
    ``.alto``, ``.componentes``, ``.bpc``, ``.espacio_color``...).  Los
    valores > 8 bits se empaquetan en 2 bytes por muestra MSB-first.
  - ``decodificar(datos, ...)`` alias de ``decodificar_jpx``.
  - ``inspeccionar_jpx(datos)``: cajas y marcadores sin decodificar píxeles.
  - ``normalizar_parametros(params)``: normaliza ``/DecodeParms`` de PDF
    (no hay parámetros obligatorios para JPX; acepta claves con ``/``).
  - ``es_jpeg2000(datos)``: detecta firma JP2/JPX o SOC.
  - Emisor Brainfuck real (al final del módulo): ``disposicion_jpx_bf``,
    ``emitir_jpx_bf``, ``emitir_jpxdecode_bf``, ``emitir_decodificador_jpx_bf``
    y ``parametros_jpx_pdf``.  Genera BF puro de 8 órdenes (celdas de 64
    bits, dialecto de ``indice.py``) que localiza el codestream JP2/J2K,
    valida SIZ/COD/QCD, parsea paquetes (tag trees, lector de bits 0xFF),
    decodifica EBCOT/MQ (19 contextos, tabla QE, MQ sin ramas), aplica la
    inversa DWT 5/3 2D, RCT inversa y empaqueta 8 bpc gris/RGB en runtime.
    Pendiente en BF (documentado en ``PLAN_BF_JPX``): 9/7, cuantización
    escalar, varios tiles/progresiones/capas, precintos/SOP/EPH, 16 bits,
    submuestreo, BYPASS/TERMALL/VSC/HT y SYCC/paleta.

Límites documentados (``JpxNoSoportado`` con mensaje claro):
  - Un tile con varias tile-parts se acepta si las cabeceras de tile están
    en la primera; no se implementan ``PPM``/``PPT`` ni ``POC`` múltiple.
  - Estilos de codeblock ``BYPASS``/``LAZY`` y ``HT`` no implementados; sí
    ``RESET``, ``TERMALL`` (segmentos MQ independientes), ``SEGESYM`` y
    ``VSC`` básico.
  - ``RGN`` (ROI) se ignora (prototipo); los paquetes vacíos, tag trees,
    longitudes con código de coma y relleno de bit 0xFF sí se respetan.
  - Pensado para imágenes de tamaño moderado: la transformada y EBCOT son
    Python puro (unos pocos MP en segundos, no un dramático gigapíxel).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import struct
import indice

__all__ = [
    'JpxError', 'JpxNoSoportado', 'ResultadoJPX', 'CajaJP2', 'InfoJPX',
    'decodificar_jpx', 'decodificar', 'inspeccionar_jpx',
    'normalizar_parametros', 'es_jpeg2000', 'parsear_cajas',
    'parsear_codestream', 'leer_cabeceras',
    'disposicion_jpx_bf', 'emitir_jpx_bf', 'emitir_jpxdecode_bf',
    'emitir_decodificador_jpx_bf', 'parametros_jpx_pdf', 'PLAN_BF_JPX',
]


class JpxError(ValueError):
    """JP2/J2K inválido o truncado."""


class JpxNoSoportado(JpxError):
    """Característica legal de JPEG 2000 fuera de este decodificador."""


# ---------------------------------------------------------------------------
# Cajas JP2
# ---------------------------------------------------------------------------

@dataclass
class CajaJP2:
    tipo: str
    inicio: int
    fin: int
    largo: int
    datos: bytes = b''

    def subcajas(self):
        if self.tipo not in ('jp2h', 'res ', 'uinf', 'jpxh', 'jp2c'):
            return []
        return list(parsear_cajas(self.datos))


FIRMA_JP2 = b'\x00\x00\x00\x0cjP  \r\n\x87\n'
FIRMA_JPX = b'\x00\x00\x00\x0cjP  \r\n\x87\x0a'


def _es_firma_jp2(d):
    return (len(d) >= 12 and d[4:8] == b'jP  ' and
            d[8:12] == b'\r\n\x87\n')


def es_jpeg2000(datos):
    """True si ``datos`` es un codestream J2K (SOC) o un fichero JP2/JPX."""
    d = bytes(datos[:16])
    return (len(d) >= 2 and d[0] == 0xFF and d[1] == 0x4F) or \
        _es_firma_jp2(d)


def parsear_cajas(datos):
    """Devuelve la lista de cajas de primer nivel de un fichero JP2/JPX."""
    d = bytes(datos)
    cajas = []
    pos = 0
    n = len(d)
    while pos + 8 <= n:
        lbox = struct.unpack_from('>I', d, pos)[0]
        tbox = d[pos + 4:pos + 8]
        cab = 8
        if lbox == 1:
            if pos + 16 > n:
                raise JpxError('caja JP2 truncada (XLBox)')
            lbox = struct.unpack_from('>Q', d, pos + 8)[0]
            cab = 16
        elif lbox == 0:
            lbox = n - pos
        if lbox < cab or pos + lbox > n:
            raise JpxError('caja JP2 %r con longitud inválida %d en %d'
                           % (tbox, lbox, pos))
        tipo = tbox.decode('latin-1')
        contenido = d[pos + cab:pos + lbox]
        cajas.append(CajaJP2(tipo, pos + cab, pos + lbox, lbox, contenido))
        if lbox == 0:
            break
        pos += lbox
    return cajas


def _leer_ihdr(d):
    if len(d) < 14:
        raise JpxError('ihdr truncada')
    alto, ancho, nc = struct.unpack_from('>IIH', d, 0)
    bpc = d[10]
    c = d[11]
    return {
        'alto': alto, 'ancho': ancho, 'componentes': nc,
        'bpc_byte': bpc, 'signed': bool(bpc & 0x80),
        'bpc': (bpc & 0x7F) + 1, 'c': c,
        'desconocido_color': bool(d[12] & 1),
    }


def _leer_colr(d):
    if len(d) < 3:
        return {'metodo': None, 'enumerado': None, 'icc': b''}
    metodo = d[0]
    prec = d[1]
    ap = d[2]
    if metodo == 1 and len(d) >= 7:
        enum = struct.unpack_from('>I', d, 3)[0]
        return {'metodo': 1, 'precedencia': prec, 'aproximacion': ap,
                'enumerado': enum, 'icc': b''}
    if metodo == 2:
        return {'metodo': 2, 'precedencia': prec, 'aproximacion': ap,
                'enumerado': None, 'icc': d[3:]}
    return {'metodo': metodo, 'precedencia': prec, 'aproximacion': ap,
            'enumerado': None, 'icc': b''}


def _leer_bpcc(d):
    return [{'bpc': (x & 0x7F) + 1, 'signed': bool(x & 0x80)} for x in d]


def _leer_pclr(d):
    if len(d) < 3:
        return None
    ne = struct.unpack_from('>H', d, 0)[0]
    npc = d[2]
    if npc == 0:
        return None
    n = d[3]
    pos = 3
    entradas = []
    for _ in range(ne):
        if pos + n > len(d):
            break
        entradas.append(list(d[pos:pos + npc * (n // npc if n % npc == 0 else n)]))
        pos += n
    return {'ne': ne, 'npc': npc, 'bpc': d[3], 'entradas': entradas}


def _leer_cmap(d):
    if len(d) < 4:
        return []
    n = struct.unpack_from('>H', d, 0)[0]
    out = []
    for i in range(n):
        p = 2 + i * 4
        if p + 4 > len(d):
            break
        out.append({
            'cmp': struct.unpack_from('>H', d, p)[0],
            'mtyp': d[p + 2],
            'pcol': d[p + 3],
        })
    return out


def _leer_cdef(d):
    if len(d) < 2:
        return []
    n = struct.unpack_from('>H', d, 0)[0]
    out = []
    for i in range(n):
        p = 2 + i * 6
        if p + 6 > len(d):
            break
        out.append({
            'cn': struct.unpack_from('>H', d, p)[0],
            'typ': struct.unpack_from('>H', d, p + 2)[0],
            'asoc': struct.unpack_from('>H', d, p + 4)[0],
        })
    return out


# Espacios de color enumerados JP2 (ISO 15444-1 Tabla M.5).
ENUM_COLOR = {
    12: 'cmyk', 16: 'rgb', 17: 'gray', 18: 'sycc',
    20: 'rgb', 21: 'ycc', 22: 'rgb', 24: 'rgb',
}


@dataclass
class InfoJPX:
    contenedor: str = 'j2k'          # 'jp2' o 'j2k'
    cajas: list = field(default_factory=list)
    codestream: bytes = b''
    ihdr: dict | None = None
    colr: dict | None = None
    bpcc: list = field(default_factory=list)
    pclr: dict | None = None
    cmap: list = field(default_factory=list)
    cdef: list = field(default_factory=list)
    codestream_offset: int = 0


def extraer_codestream(datos):
    """Separa el codestream J2K del contenedor JP2/JPX (o lo devuelve tal cual)."""
    d = bytes(datos)
    if d[:2] == b'\xff\x4f':
        return d, InfoJPX(contenedor='j2k', codestream=d)
    if not _es_firma_jp2(d):
        raise JpxError('no es JPEG 2000 (ni SOC FF4F ni firma JP2)')
    info = InfoJPX(contenedor='jp2')
    cajas = parsear_cajas(d)
    info.cajas = cajas
    for c in cajas:
        if c.tipo == 'jp2h':
            for sc in parsear_cajas(c.datos):
                if sc.tipo == 'ihdr':
                    info.ihdr = _leer_ihdr(sc.datos)
                elif sc.tipo == 'colr':
                    if info.colr is None or (sc.datos[:1] == b'\x01'):
                        info.colr = _leer_colr(sc.datos)
                elif sc.tipo == 'bpcc':
                    info.bpcc = _leer_bpcc(sc.datos)
                elif sc.tipo == 'pclr':
                    info.pclr = _leer_pclr(sc.datos)
                elif sc.tipo == 'cmap':
                    info.cmap = _leer_cmap(sc.datos)
                elif sc.tipo == 'cdef':
                    info.cdef = _leer_cdef(sc.datos)
        elif c.tipo == 'jp2c':
            info.codestream = c.datos
            info.codestream_offset = c.inicio
            break
    if not info.codestream:
        raise JpxError('JP2 sin caja jp2c (codestream)')
    return info.codestream, info


# ---------------------------------------------------------------------------
# Marcadores del codestream
# ---------------------------------------------------------------------------

M_SOC = 0x4F
M_CAP = 0x50
M_SIZ = 0x51
M_COD = 0x52
M_COC = 0x53
M_TLM = 0x55
M_PLM = 0x57
M_PLT = 0x58
M_QCD = 0x5C
M_QCC = 0x5D
M_RGN = 0x5E
M_POC = 0x5F
M_PPM = 0x60
M_PPT = 0x61
M_CRG = 0x63
M_COM = 0x64
M_SOT = 0x90
M_SOP = 0x91
M_EPH = 0x92
M_SOD = 0x93
M_EOC = 0xD9


@dataclass
class ComponenteSIZ:
    ssiz: int = 8
    firmado: bool = False
    xrsiz: int = 1
    yrsiz: int = 1


@dataclass
class BandaCod:
    indice: int          # 0 LL, 1 HL, 2 LH, 3 HH (bandno OpenJPEG)
    x0: int
    y0: int
    x1: int
    y1: int
    numbps: int = 0
    expn: int = 0
    mant: int = 0
    pasos: float = 1.0
    quant_style: int = 0
    # por precinct: rejilla de codeblocks y tag trees
    precincts: list = field(default_factory=list)

    @property
    def ancho(self):
        return max(0, self.x1 - self.x0)

    @property
    def alto(self):
        return max(0, self.y1 - self.y0)


@dataclass
class PrecintoBanda:
    x0: int
    y0: int
    x1: int
    y1: int
    cw: int
    ch: int
    cblk_x0: int
    cblk_y0: int
    cblk_w_exp: int
    cblk_h_exp: int
    cblks: list = field(default_factory=list)
    incltree: object = None
    imsbtree: object = None


@dataclass
class CodigoBloque:
    x0: int = 0
    y0: int = 0
    x1: int = 0
    y1: int = 0
    ancho: int = 0
    alto: int = 0
    numpasses_previos: int = 0
    numlenbits: int = 3
    numbps: int = 0
    first_included: bool = False
    # segmentos: [{'maxpasses', 'numpasses', 'newpasses', 'newlen', 'datos'}]
    segmentos: list = field(default_factory=list)
    datos_totales: int = 0

    def anadir_datos(self, trozo):
        """Añade bytes al último segmento y actualiza contadores."""
        seg = self.segmentos[-1]
        seg['datos'] += trozo
        seg['numpasses'] += seg['newpasses']
        self.numpasses_previos += seg['newpasses']
        seg['newpasses'] = 0

    @property
    def datos_concatenados(self):
        return b''.join(s['datos'] for s in self.segmentos)

    @property
    def passes_totales(self):
        return sum(s['numpasses'] for s in self.segmentos)


@dataclass
class ResolucionCod:
    r: int
    level_no: int
    x0: int
    y0: int
    x1: int
    y1: int
    pdx: int = 15
    pdy: int = 15
    pw: int = 1
    ph: int = 1
    bandas: list = field(default_factory=list)

    @property
    def ancho(self):
        return max(0, self.x1 - self.x0)

    @property
    def alto(self):
        return max(0, self.y1 - self.y0)


@dataclass
class Codificacion:
    scod: int = 0
    progresion: int = 0
    capas: int = 1
    mct: int = 0
    nres: int = 1
    cbw_exp: int = 6
    cbh_exp: int = 6
    cblksty: int = 0
    transformada: int = 1       # 1 = 5/3 reversible, 0 = 9/7
    precincts: list = None
    qntsty: int = 0
    guard_bits: int = 2
    pasos_q: list = None


@dataclass
class TileCod:
    indice: int
    x0: int
    y0: int
    x1: int
    y1: int
    datos: bytes = b''
    cabeceras: list = field(default_factory=list)
    tpsot: int = 0


def _ceil_div(a, b):
    return -((-a) // b)


def _ceildivpow2(a, n):
    if n <= 0:
        return a
    return -((-a) >> n)


def _floordivpow2(a, n):
    if n <= 0:
        return a
    return a >> n


def _u16(d, p):
    if p + 2 > len(d):
        raise JpxError('marcador truncado')
    return struct.unpack_from('>H', d, p)[0]


def _u32(d, p):
    if p + 4 > len(d):
        raise JpxError('marcador truncado')
    return struct.unpack_from('>I', d, p)[0]


@dataclass
class Codestream:
    siz: dict = None
    cod: Codificacion = None
    coc: dict = field(default_factory=dict)     # comp -> Codificacion
    qcd: Codificacion = None
    qcc: dict = field(default_factory=dict)     # comp -> (qntsty, guard, pasos)
    tiles: dict = field(default_factory=dict)   # indice -> TileCod
    orden_tiles: list = field(default_factory=list)
    cap: list = field(default_factory=list)
    main_markers: list = field(default_factory=list)
    pocs: list = field(default_factory=list)
    com: list = field(default_factory=list)
    advertencias: list = field(default_factory=list)


def _leer_siz(payload):
    if len(payload) < 36:
        raise JpxError('SIZ demasiado corto')
    rsiz = _u16(payload, 0)
    xsiz, ysiz, xosiz, yosiz = struct.unpack_from('>IIII', payload, 2)
    xtsiz, ytsiz, xtosiz, ytosiz = struct.unpack_from('>IIII', payload, 18)
    csiz = _u16(payload, 34)
    if csiz == 0 or len(payload) < 36 + 3 * csiz:
        raise JpxError('SIZ con Csiz inválido %d' % csiz)
    comps = []
    for i in range(csiz):
        p = 36 + 3 * i
        ssiz = payload[p]
        comps.append(ComponenteSIZ(
            ssiz=(ssiz & 0x7F) + 1, firmado=bool(ssiz & 0x80),
            xrsiz=payload[p + 1], yrsiz=payload[p + 2]))
    return {
        'rsiz': rsiz, 'xsiz': xsiz, 'ysiz': ysiz, 'xosiz': xosiz,
        'yosiz': yosiz, 'xtsiz': xtsiz, 'ytsiz': ytsiz,
        'xtosiz': xtosiz, 'ytosiz': ytosiz, 'csiz': csiz, 'comps': comps,
    }


def _leer_spcod(d, p, scod, nres_expected=None):
    """Lee SPcod/SPcoc desde ``p``; devuelve (campos, nueva_pos)."""
    if p + 5 > len(d):
        raise JpxError('COD/COC truncado')
    nres = d[p] + 1
    cbw = d[p + 1] + 2
    cbh = d[p + 2] + 2
    cblksty = d[p + 3]
    transf = d[p + 4]
    p += 5
    precincts = None
    if scod & 1:
        if p + nres > len(d):
            raise JpxError('precintos COD truncados')
        precincts = []
        for i in range(nres):
            v = d[p + i]
            precincts.append((v & 0x0F, (v >> 4) & 0x0F))
        p += nres
    return {
        'nres': nres, 'cbw_exp': cbw, 'cbh_exp': cbh,
        'cblksty': cblksty, 'transformada': transf,
        'precincts': precincts,
    }, p


def _nueva_codificacion():
    return Codificacion(precincts=None, pasos_q=None)


def _parse_cod(d):
    if len(d) < 10:
        raise JpxError('COD truncado')
    c = _nueva_codificacion()
    c.scod = d[0]
    c.progresion = d[1]
    c.capas = _u16(d, 2)
    c.mct = d[4]
    sp, fin = _leer_spcod(d, 5, c.scod)
    c.__dict__.update(sp)
    c._longitud_spcod = fin
    return c


def _parse_coc(d, csiz):
    c = _nueva_codificacion()
    p = 0
    if csiz < 257:
        comp = d[0]
        p = 1
    else:
        comp = _u16(d, 0)
        p = 2
    c.scod = d[p]
    p += 1
    sp, fin = _leer_spcod(d, p, c.scod)
    c.__dict__.update(sp)
    return comp, c


def _parse_qcd(d, nres_hint=1):
    if len(d) < 1:
        raise JpxError('QCD truncado')
    sqcd = d[0]
    qntsty = sqcd & 0x1F
    guard = sqcd >> 5
    pasos = []
    rest = d[1:]
    if qntsty == 0:
        for x in rest:
            pasos.append({'expn': x >> 3, 'mant': 0})
    elif qntsty == 1:
        if len(rest) < 2:
            raise JpxError('QCD escalar derivada truncada')
        w = (rest[0] << 8) | rest[1]
        pasos.append({'expn': w >> 11, 'mant': w & 0x7ff})
        # El resto de bandas se deriva en _pasos_para_banda.
    elif qntsty == 2:
        for i in range(0, len(rest) - 1, 2):
            w = (rest[i] << 8) | rest[i + 1]
            pasos.append({'expn': w >> 11, 'mant': w & 0x7ff})
    else:
        raise JpxNoSoportado('estilo de cuantización %d desconocido' % qntsty)
    return qntsty, guard, pasos


def _parse_qcc(d, csiz):
    if csiz < 257:
        comp = d[0]
        p = 1
    else:
        comp = _u16(d, 0)
        p = 2
    q = _parse_qcd(d[p:])
    return comp, q


def parsear_cabecera_tile(datos, pos, fin, codestream):
    """Lee marcadores entre SOT y SOD; devuelve (pos_sod, marcadores)."""
    markers = []
    while pos + 2 <= fin:
        if datos[pos] != 0xFF:
            raise JpxError('se esperaba marcador en tile header (offset %d)' % pos)
        m = datos[pos + 1]
        if m == M_SOD:
            return pos + 2, markers
        if m in (M_SOP, M_EPH) or m == 0x00:
            raise JpxError('marcador inesperado %02X en cabecera de tile' % m)
        if pos + 4 > fin:
            raise JpxError('marcador truncado en tile header')
        largo = _u16(datos, pos + 2)
        if largo < 2 or pos + 2 + largo > fin:
            raise JpxError('longitud de marcador %02X inválida' % m)
        payload = datos[pos + 4:pos + 2 + largo]
        markers.append((m, payload))
        pos += 2 + largo
    raise JpxError('tile header sin SOD')


def parsear_codestream(datos):
    """Parsea todos los marcadores y devuelve un ``Codestream`` con tiles y datos.

    No decodifica paquetes ni píxeles: es la base de ``inspeccionar_jpx`` y del
    decodificador.  Los segmentos ``SOT`` se respetan con ``Psot`` (o hasta
    ``EOC`` si ``Psot`` es 0).
    """
    d = bytes(datos)
    n = len(d)
    if n < 4 or d[0] != 0xFF or d[1] != M_SOC:
        raise JpxError('codestream sin SOC')
    cs = Codestream()
    pos = 2
    # Cabecera principal hasta SOT
    while pos + 2 <= n:
        if d[pos] != 0xFF:
            raise JpxError('se esperaba marcador en offset %d' % pos)
        # saltar rellenos FF
        while pos < n and d[pos] == 0xFF and pos + 1 < n and d[pos + 1] == 0xFF:
            pos += 1
        if pos + 2 > n:
            raise JpxError('marcador truncado')
        m = d[pos + 1]
        if m == M_SOT:
            break
        if m == M_EOC:
            return cs
        if m in (M_SOC, M_SOD, M_SOP, M_EPH):
            raise JpxError('marcador %02X inesperado en cabecera principal' % m)
        if pos + 4 > n:
            raise JpxError('marcador truncado')
        largo = _u16(d, pos + 2)
        if largo < 2 or pos + 2 + largo > n:
            raise JpxError('longitud de marcador %02X inválida' % m)
        payload = d[pos + 4:pos + 2 + largo]
        cs.main_markers.append((m, payload))
        if m == M_SIZ:
            cs.siz = _leer_siz(payload)
        elif m == M_COD:
            cs.cod = _parse_cod(payload)
        elif m == M_COC:
            comp, c = _parse_coc(payload, cs.siz['csiz'] if cs.siz else 1)
            cs.coc[comp] = c
        elif m == M_QCD:
            qnt, guard, pasos = _parse_qcd(payload)
            cs.qcd = (qnt, guard, pasos)
        elif m == M_QCC:
            comp, q = _parse_qcc(payload, cs.siz['csiz'] if cs.siz else 1)
            cs.qcc[comp] = q
        elif m == M_POC:
            cs.pocs.append(payload)
            cs.advertencias.append('POC presente: se ignora progresión múltiple')
        elif m == M_PPM:
            cs.advertencias.append('PPM presente: no soportado')
        elif m == M_PPT:
            cs.advertencias.append('PPT presente: no soportado')
        elif m == M_CAP:
            cs.cap.append(payload)
        elif m == M_COM:
            cs.com.append(payload)
        # TLM, PLM, PLT, RGN, CRG: se reconocen y se ignoran (longitud ya saltada)
        pos += 2 + largo
    if cs.siz is None or cs.cod is None:
        raise JpxError('faltan SIZ o COD en la cabecera principal')
    # Tile-parts
    while pos + 2 <= n:
        if d[pos] != 0xFF:
            raise JpxError('se esperaba SOT en offset %d' % pos)
        while pos + 1 < n and d[pos + 1] == 0xFF:
            pos += 1
        m = d[pos + 1]
        if m == M_EOC:
            break
        if m != M_SOT:
            raise JpxError('marcador %02X fuera de tile-part en offset %d' % (m, pos))
        if pos + 12 > n:
            raise JpxError('SOT truncado')
        largo = _u16(d, pos + 2)
        if largo != 10 or pos + 2 + largo > n:
            raise JpxError('longitud SOT inválida %d' % largo)
        p = pos + 4
        isot = _u16(d, p)
        psot = _u32(d, p + 2)
        tpsot = d[p + 6]
        tnsot = d[p + 7]
        sod_pos, markers = parsear_cabecera_tile(d, pos + 2 + largo, n, cs)
        inicio_datos = sod_pos
        if psot == 0:
            fin = n
            # buscar EOC al final; si hay otro SOT con FF90, cortar allí
            k = d.find(b'\xff\xd9', inicio_datos)
            if k != -1:
                fin = k
        else:
            fin = pos + psot
            if fin > n or fin < inicio_datos:
                raise JpxError('Psot=%d fuera del codestream' % psot)
        datos_tile = d[inicio_datos:fin]
        t = cs.tiles.get(isot)
        if t is None:
            x0, y0, x1, y1 = _limites_tile(cs.siz, isot)
            t = TileCod(isot, x0, y0, x1, y1)
            cs.tiles[isot] = t
            cs.orden_tiles.append(isot)
        if tpsot == 0 or not t.cabeceras:
            t.cabeceras.extend(markers)
        t.datos += datos_tile
        if tpsot > 0:
            cs.advertencias.append('tile %d con varias tile-parts (tpsot=%d)' % (isot, tpsot))
        pos = fin
        if pos < n and d[pos] == 0xFF and pos + 1 < n and d[pos + 1] == 0xFF:
            pos += 1
    return cs


def _num_tiles(siz):
    ntx = _ceil_div(siz['xsiz'] - siz['xtosiz'], siz['xtsiz'])
    nty = _ceil_div(siz['ysiz'] - siz['ytosiz'], siz['ytsiz'])
    return max(0, ntx), max(0, nty)


def _limites_tile(siz, isot):
    ntx, nty = _num_tiles(siz)
    if isot >= ntx * nty:
        raise JpxError('índice de tile %d fuera de rango (%dx%d)' % (isot, ntx, nty))
    tx = isot % ntx
    ty = isot // ntx
    x0 = max(siz['xtosiz'] + tx * siz['xtsiz'], siz['xosiz'])
    x1 = min(siz['xtosiz'] + (tx + 1) * siz['xtsiz'], siz['xsiz'])
    y0 = max(siz['ytosiz'] + ty * siz['ytsiz'], siz['yosiz'])
    y1 = min(siz['ytosiz'] + (ty + 1) * siz['ytsiz'], siz['ysiz'])
    return x0, y0, x1, y1


# ---------------------------------------------------------------------------
# Decodificador aritmético MQ (ISO 15444-1 C.3 / T.88 E)
# ---------------------------------------------------------------------------

# Tabla de estados MQ: (Qe, NMPS, NLPS, SWITCH)
MQ_ESTADOS = (
    (0x5601, 1, 1, 1), (0x3401, 2, 6, 0), (0x1801, 3, 9, 0),
    (0x0AC1, 4, 12, 0), (0x0521, 5, 29, 0), (0x0221, 38, 33, 0),
    (0x5601, 7, 6, 1), (0x5401, 8, 14, 0), (0x4801, 9, 14, 0),
    (0x3801, 10, 14, 0), (0x3001, 11, 17, 0), (0x2401, 12, 18, 0),
    (0x1C01, 13, 20, 0), (0x1601, 29, 21, 0), (0x5601, 15, 14, 1),
    (0x5401, 16, 14, 0), (0x5101, 17, 15, 0), (0x4801, 18, 16, 0),
    (0x3801, 19, 17, 0), (0x3401, 20, 18, 0), (0x3001, 21, 19, 0),
    (0x2801, 22, 19, 0), (0x2401, 23, 20, 0), (0x2201, 24, 21, 0),
    (0x1C01, 25, 22, 0), (0x1801, 26, 23, 0), (0x1601, 27, 24, 0),
    (0x1401, 28, 25, 0), (0x1201, 29, 26, 0), (0x1101, 30, 27, 0),
    (0x0AC1, 31, 28, 0), (0x09C1, 32, 29, 0), (0x08A1, 33, 30, 0),
    (0x0521, 34, 31, 0), (0x0441, 35, 32, 0), (0x02A1, 36, 33, 0),
    (0x0221, 37, 34, 0), (0x0141, 38, 35, 0), (0x0111, 39, 36, 0),
    (0x0085, 40, 37, 0), (0x0049, 41, 38, 0), (0x0025, 42, 39, 0),
    (0x0015, 43, 40, 0), (0x0009, 44, 41, 0), (0x0005, 45, 42, 0),
    (0x0001, 45, 43, 0), (0x5601, 46, 46, 0),
)
_QE = [e[0] for e in MQ_ESTADOS]
_NMPS = [e[1] for e in MQ_ESTADOS]
_NLPS = [e[2] for e in MQ_ESTADOS]
_SWITCH = [e[3] for e in MQ_ESTADOS]

# Estados iniciales EBCOT: 19 contextos.  ZC(0)=4, AGG(17)=3, UNI(18)=46.
_CTX_INICIAL = [0] * 19
_CTX_INICIAL[0] = 4
_CTX_INICIAL[17] = 3
_CTX_INICIAL[18] = 46
_MPS_INICIAL = [0] * 19


class MQDecoder:
    """Decodificador MQ de JPEG 2000 / EBCOT con 19 contextos persistentes."""
    __slots__ = ('datos', 'n', 'bp', 'c', 'a', 'ct', 'estado', 'mps',
                 'veces_fin', 'fin_marcador')

    def __init__(self, datos, ctx_estados=None, ctx_mps=None):
        self.datos = bytes(datos)
        self.n = len(self.datos)
        self.bp = 0
        self.veces_fin = 0
        self.fin_marcador = False
        self.a = 0x8000
        # C inicial = primer byte <<16 + BYTEIN (con marcador sintético FF FF)
        primero = self.datos[0] if self.n > 0 else 0xFF
        self.c = primero << 16
        self.ct = 0
        self._bytein()
        self.c = (self.c << 7) & 0xFFFFFFFF
        self.ct -= 7
        if ctx_estados is None:
            self.estado = list(_CTX_INICIAL)
            self.mps = list(_MPS_INICIAL)
        else:
            self.estado = list(ctx_estados)
            self.mps = list(ctx_mps)

    def _byte(self, i):
        if i < self.n:
            return self.datos[i]
        return 0xFF

    def _bytein(self):
        bp = self.bp
        actual = self._byte(bp)
        siguiente = self._byte(bp + 1)
        if actual == 0xFF:
            if siguiente > 0x8F:
                self.c = (self.c + 0xFF00) & 0xFFFFFFFF
                self.ct = 8
                self.veces_fin += 1
                self.fin_marcador = True
            else:
                self.bp = bp + 1
                self.c = (self.c + (siguiente << 9)) & 0xFFFFFFFF
                self.ct = 7
        else:
            self.bp = bp + 1
            self.c = (self.c + (siguiente << 8)) & 0xFFFFFFFF
            self.ct = 8

    def reiniciar_contextos(self):
        self.estado = list(_CTX_INICIAL)
        self.mps = list(_MPS_INICIAL)

    def decodificar(self, cx):
        est = self.estado[cx]
        mps = self.mps[cx]
        qe = _QE[est]
        a = self.a - qe
        c = self.c
        if (c >> 16) < qe:
            # intercambio LPS
            if a < qe:
                a = qe
                d = mps
                est = _NMPS[est]
            else:
                a = qe
                d = 1 - mps
                if _SWITCH[est]:
                    mps ^= 1
                est = _NLPS[est]
            self.a = a
            self.estado[cx] = est
            self.mps[cx] = mps
            self._renormd()
            return d
        c = (c - (qe << 16)) & 0xFFFFFFFF
        if (a & 0x8000) == 0:
            # intercambio MPS
            if a < qe:
                d = 1 - mps
                if _SWITCH[est]:
                    mps ^= 1
                est = _NLPS[est]
            else:
                d = mps
                est = _NMPS[est]
            self.a = a
            self.estado[cx] = est
            self.mps[cx] = mps
            self.c = c
            self._renormd()
            return d
        self.a = a
        self.c = c
        return mps

    def _renormd(self):
        a = self.a
        c = self.c
        ct = self.ct
        while True:
            if ct == 0:
                self.c = c
                self._bytein()
                c = self.c
                ct = self.ct
            a <<= 1
            c = (c << 1) & 0xFFFFFFFF
            ct -= 1
            if a & 0x8000:
                break
        self.a = a
        self.c = c
        self.ct = ct


# ---------------------------------------------------------------------------
# Lector de bits de cabecera de paquete (con bit de relleno tras 0xFF)
# ---------------------------------------------------------------------------

class LectorBitsPaquete:
    """Bits MSB-first de cabecera de paquete (ISO 15444-1 B.10 / bio.c).

    Cualquier byte 0xFF consume su propio byte con 8 bits y hace que el
    siguiente byte aporte sólo 7 bits (su MSB es relleno 0).  ``alinear``
    replica ``opj_bio_inalign``: si el último byte cargado fue 0xFF, consume
    además el byte de relleno.
    """
    __slots__ = ('datos', 'n', 'p', 'buf', 'ct', 'inicio', 'prev_ff',
                 'ultimo_byte')

    def __init__(self, datos, pos):
        self.datos = bytes(datos)
        self.n = len(self.datos)
        self.p = pos
        self.buf = 0
        self.ct = 0
        self.inicio = pos
        self.prev_ff = False
        self.ultimo_byte = -1

    def _cargar(self):
        if self.p >= self.n:
            b = 0
            self.p += 1
        else:
            b = self.datos[self.p]
            self.p += 1
        if self.prev_ff:
            self.buf = b & 0x7F
            self.ct = 7
        else:
            self.buf = b
            self.ct = 8
        self.prev_ff = (b == 0xFF)
        self.ultimo_byte = b

    def bit(self):
        if self.ct == 0:
            self._cargar()
        self.ct -= 1
        return (self.buf >> self.ct) & 1

    def bits(self, k):
        v = 0
        for _ in range(k):
            v = (v << 1) | self.bit()
        return v

    def alinear(self):
        """Consume hasta frontera de byte; devuelve el offset del siguiente byte."""
        if self.ultimo_byte == 0xFF:
            # opj_bio_inalign: carga el byte de relleno tras 0xFF
            self.p += 1
        self.ct = 0
        self.buf = 0
        self.prev_ff = False
        self.ultimo_byte = -1
        return self.p


# ---------------------------------------------------------------------------
# Tag tree (T.88 / ISO 15444-1 B.10.2)
# ---------------------------------------------------------------------------

class ArbolEtiquetas:
    """Tag tree de ``w x h`` hojas; copia la semántica de ``opj_tgt_decode``."""
    __slots__ = ('w', 'h', 'niveles')

    def __init__(self, w, h):
        self.w = max(0, int(w))
        self.h = max(0, int(h))
        self.niveles = []
        ww, hh = max(1, self.w), max(1, self.h)
        while True:
            n = ww * hh
            self.niveles.append({
                'valor': [999] * n,
                'low': [0] * n,
                'w': ww, 'h': hh,
            })
            if ww == 1 and hh == 1:
                break
            ww = (ww + 1) // 2
            hh = (hh + 1) // 2

    def decodificar(self, lector, x, y, umbral):
        """Decodifica la hoja ``(x,y)`` hasta ``umbral``.

        Devuelve ``True`` si el valor de la hoja quedó por debajo de
        ``umbral`` (incluida en la capa), como ``opj_tgt_decode``.  Si se usa un
        umbral enorme, deja el valor exacto en ``self.valor_hoja(x,y)``.
        """
        if not self.niveles:
            return False
        path = []
        xx, yy = int(x), int(y)
        for arr in self.niveles:
            ww, hh = arr['w'], arr['h']
            if xx >= ww or yy >= hh:
                return False
            path.append((arr, yy * ww + xx))
            if ww == 1 and hh == 1:
                break
            xx //= 2
            yy //= 2
        low = 0
        for arr, idx in reversed(path):
            valores = arr['valor']
            lows = arr['low']
            if low > lows[idx]:
                lows[idx] = low
            else:
                low = lows[idx]
            val = valores[idx]
            while low < umbral and low < val:
                if lector.bit():
                    valores[idx] = low
                    val = low
                else:
                    low += 1
            lows[idx] = low
        arr, idx = path[0]
        return arr['valor'][idx] < umbral

    def valor_exacto(self, lector, x, y):
        """Decodifica un valor sin umbral (p. ej. planos cero: bucle de OpenJPEG)."""
        # Bucle equivalente a: i=0; while not decode(..., i): i+=1
        i = 0
        while not self.decodificar(lector, x, y, i):
            i += 1
            if i > 64:
                raise JpxError('IMSb tag tree absurdo (>64)')
        return i


# ---------------------------------------------------------------------------
# Construcción de estructuras de tile, cuantización y paquetes
# ---------------------------------------------------------------------------

def _cod_para(cs, comp):
    base = cs.cod
    esp = cs.coc.get(comp)
    if esp is None:
        return base
    c = _nueva_codificacion()
    c.__dict__.update(base.__dict__)
    c.scod = esp.scod
    for k in ('nres', 'cbw_exp', 'cbh_exp', 'cblksty', 'transformada',
              'precincts'):
        setattr(c, k, getattr(esp, k))
    return c


def _quant_para(cs, comp):
    if comp in cs.qcc:
        qnt, guard, pasos = cs.qcc[comp]
    elif cs.qcd is not None:
        qnt, guard, pasos = cs.qcd
    else:
        raise JpxError('sin QCD/QCC')
    return qnt, guard, list(pasos)


def _paso_banda(pasos, qnt, guard, comp_prec, comp_firmado, bandno, nres, r):
    """Devuelve (expn, mant, numbps, pasos_real) para una banda.

    ``bandno``: 0 LL, 1 HL, 2 LH, 3 HH.  ``r``: resolución (0 = LL).
    Índice en la lista de pasos: 0 para LL; para r>0: 1 + 3*(r-1)+...,
    que coincide con el orden de bandas por resolución.
    """
    if r == 0:
        idx = 0
    else:
        # r=1 -> banda nivel más profundo, índices 1..3; r=2 -> 4..6
        idx = 1 + 3 * (r - 1) + (bandno - 1)
    if qnt == 1:
        if not pasos:
            raise JpxError('QCD escalar derivada sin pasos')
        e0 = pasos[0]['expn']
        m0 = pasos[0]['mant']
        nb = (idx - 1) // 3 if idx > 0 else 0
        expn = max(0, e0 - nb)
        mant = m0
    elif qnt == 0:
        if idx < len(pasos):
            expn, mant = pasos[idx]['expn'], 0
        elif pasos:
            expn, mant = pasos[-1]['expn'], 0
        else:
            expn, mant = comp_prec, 0
    else:
        if idx < len(pasos):
            expn, mant = pasos[idx]['expn'], pasos[idx]['mant']
        elif pasos:
            expn, mant = pasos[-1]['expn'], pasos[-1]['mant']
        else:
            expn, mant = comp_prec, 0
    numbps = expn + guard - 1
    # Paso de reconstrucción (tcd.c): en decodificación irreversible
    # (`!isEncoder && qmfbid==0`) log2_gain es 0 para TODAS las bandas; el
    # factor extra de two_invK de la 9/7 se compensa así.
    Rb = comp_prec
    pasos_real = (1.0 + mant / 2048.0) * (2.0 ** (Rb - expn))
    return expn, mant, numbps, pasos_real


def _construir_tile(cs, tile, info_jpx=None):
    """Construye resoluciones/bandas/codeblocks y decodifica los paquetes."""
    siz = cs.siz
    ncomp = siz['csiz']
    # Parámetros de tile: cabeceras SOT...SOD pueden redefinir COD/COC/QCD/QCC
    tile_cod = cs.cod
    tile_coc = {}
    tile_qcd = cs.qcd
    tile_qcc = {}
    scod_tile = cs.cod
    for m, payload in tile.cabeceras:
        if m == M_COD:
            tile_cod = _parse_cod(payload)
        elif m == M_COC:
            comp, c = _parse_coc(payload, ncomp)
            tile_coc[comp] = c
        elif m == M_QCD:
            tile_qcd = _parse_qcd(payload)
        elif m == M_QCC:
            comp, q = _parse_qcc(payload, ncomp)
            tile_qcc[comp] = q
    # Sustituir temporalmente en cs para reutilizar _cod_para/_quant_para
    cs_eff = Codestream(cod=tile_cod, coc=tile_coc, qcd=tile_qcd,
                        qcc=tile_qcc)
    # Datos de paquetes
    datos = bytearray(tile.datos)
    if any(m == M_PPT for m, _ in tile.cabeceras):
        raise JpxNoSoportado('PPT no implementado')
    if any(m == M_PPM for m, _ in cs.main_markers):
        raise JpxNoSoportado('PPM no implementado')

    comps = []
    for comp in range(ncomp):
        cod = _cod_para(cs_eff, comp)
        if cod.cblksty & 0xC0:
            raise JpxNoSoportado('codeblocks HT/HTMIXED (cblksty=0x%02x) no implementados' % cod.cblksty)
        if cod.cblksty & 0x01:
            raise JpxNoSoportado('codeblocks BYPASS/LAZY (cblksty=0x%02x) no implementados' % cod.cblksty)
        qnt, guard, pasos = _quant_para(cs_eff, comp)
        csiz = siz['comps'][comp]
        prec = csiz.ssiz
        dx, dy = csiz.xrsiz, csiz.yrsiz
        tcx0, tcy0 = _ceil_div(tile.x0, dx), _ceil_div(tile.y0, dy)
        tcx1, tcy1 = _ceil_div(tile.x1, dx), _ceil_div(tile.y1, dy)
        nres = cod.nres
        if cod.precincts is None:
            prcw = [15] * nres
            prch = [15] * nres
        else:
            prcw = [p[0] for p in cod.precincts]
            prch = [p[1] for p in cod.precincts]
        resoluciones = []
        for r in range(nres):
            lev = nres - 1 - r
            rx0 = _ceildivpow2(tcx0, lev)
            ry0 = _ceildivpow2(tcy0, lev)
            rx1 = _ceildivpow2(tcx1, lev)
            ry1 = _ceildivpow2(tcy1, lev)
            pdx, pdy = prcw[r], prch[r]
            if rx0 == rx1:
                pw = 0
            else:
                pw = _ceildivpow2(rx1, pdx) - _floordivpow2(rx0, pdx)
            if ry0 == ry1:
                ph = 0
            else:
                ph = _ceildivpow2(ry1, pdy) - _floordivpow2(ry0, pdy)
            tl_prc_x = _floordivpow2(rx0, pdx) << pdx
            tl_prc_y = _floordivpow2(ry0, pdy) << pdy
            res = ResolucionCod(r, lev, rx0, ry0, rx1, ry1, pdx, pdy,
                                 pw, ph)
            if r == 0:
                band_defs = [(0, 0)]
            else:
                band_defs = [(1, 1), (2, 2), (3, 3)]  # bandno OpenJPEG
            for orient, _ in band_defs:
                # bandno OpenJPEG: 0 LL, 1 HL(alto x, bajo y), 2 LH, 3 HH
                if r == 0:
                    bx0, by0 = rx0, ry0
                    bx1, by1 = rx1, ry1
                    bandno = 0
                else:
                    nb = nres - r  # level_no (OpenJPEG) = Nl - r
                    # orient: 1=HL (x high), 2=LH (y high), 3=HH
                    x_high = orient & 1
                    y_high = (orient >> 1) & 1
                    # OpenJPEG: eje bajo = ceildivpow2(tcx, nb); eje alto =
                    # ceildivpow2(tcx - 2^(nb-1), nb) (no es floor(tcx/2^nb)
                    # cuando el tamaño es impar).
                    despl = 1 << (nb - 1)
                    if x_high:
                        bx0 = _ceildivpow2(tcx0 - despl, nb)
                        bx1 = _ceildivpow2(tcx1 - despl, nb)
                    else:
                        bx0 = _ceildivpow2(tcx0, nb)
                        bx1 = _ceildivpow2(tcx1, nb)
                    if y_high:
                        by0 = _ceildivpow2(tcy0 - despl, nb)
                        by1 = _ceildivpow2(tcy1 - despl, nb)
                    else:
                        by0 = _ceildivpow2(tcy0, nb)
                        by1 = _ceildivpow2(tcy1, nb)
                    bandno = orient
                expn, mant, numbps, pasos_real = _paso_banda(
                    pasos, qnt, guard, prec, csiz.firmado, bandno, nres, r)
                b = BandaCod(bandno, bx0, by0, bx1, by1, numbps, expn,
                             mant, pasos_real, qnt)
                # Precintos de esta banda
                if r == 0:
                    cbg_exp_x, cbg_exp_y = pdx, pdy
                    tlcbg_x, tlcbg_y = tl_prc_x, tl_prc_y
                else:
                    cbg_exp_x, cbg_exp_y = max(0, pdx - 1), max(0, pdy - 1)
                    tlcbg_x, tlcbg_y = _ceildivpow2(tl_prc_x, 1), _ceildivpow2(tl_prc_y, 1)
                cblk_w_exp = min(cod.cbw_exp, cbg_exp_x)
                cblk_h_exp = min(cod.cbh_exp, cbg_exp_y)
                for precno in range(max(0, pw * ph)):
                    if pw == 0:
                        break
                    px = precno % pw
                    py = precno // pw
                    cbgx = tlcbg_x + px * (1 << cbg_exp_x)
                    cbgy = tlcbg_y + py * (1 << cbg_exp_y)
                    cbgxe = cbgx + (1 << cbg_exp_x)
                    cbgye = cbgy + (1 << cbg_exp_y)
                    prx0 = max(cbgx, bx0)
                    pry0 = max(cbgy, by0)
                    prx1 = min(cbgxe, bx1)
                    pry1 = min(cbgye, by1)
                    if prx1 < prx0:
                        prx1 = prx0
                    if pry1 < pry0:
                        pry1 = pry0
                    tlcblkx = _floordivpow2(prx0, cblk_w_exp) << cblk_w_exp
                    tlcblky = _floordivpow2(pry0, cblk_h_exp) << cblk_h_exp
                    brcblkx = _ceildivpow2(prx1, cblk_w_exp) << cblk_w_exp
                    brcblky = _ceildivpow2(pry1, cblk_h_exp) << cblk_h_exp
                    cw = max(0, (brcblkx - tlcblkx) >> cblk_w_exp)
                    ch = max(0, (brcblky - tlcblky) >> cblk_h_exp)
                    pb = PrecintoBanda(prx0, pry0, prx1, pry1, cw, ch,
                                       tlcblkx, tlcblky, cblk_w_exp,
                                       cblk_h_exp)
                    for cy in range(ch):
                        for cx in range(cw):
                            x0c = max(bx0, tlcblkx + (cx << cblk_w_exp))
                            y0c = max(by0, tlcblky + (cy << cblk_h_exp))
                            x1c = min(bx1, tlcblkx + ((cx + 1) << cblk_w_exp))
                            y1c = min(by1, tlcblky + ((cy + 1) << cblk_h_exp))
                            cb = CodigoBloque(x0c, y0c, x1c, y1c,
                                              max(0, x1c - x0c),
                                              max(0, y1c - y0c))
                            pb.cblks.append(cb)
                    pb.incltree = ArbolEtiquetas(cw, ch)
                    pb.imsbtree = ArbolEtiquetas(cw, ch)
                    b.precincts.append(pb)
                res.bandas.append(b)
            resoluciones.append(res)
        comps.append({
            'cod': cod, 'qnt': qnt, 'guard': guard, 'pasos': pasos,
            'resoluciones': resoluciones, 'prec': prec,
            'firmado': csiz.firmado, 'dx': dx, 'dy': dy,
            'tcx0': tcx0, 'tcy0': tcy0, 'tcx1': tcx1, 'tcy1': tcy1,
        })

    # --- iteración de paquetes ---
    orden = tile_cod.progresion
    max_capas = tile_cod.capas
    lista_paquetes = _orden_paquetes(comps, max_capas, orden, tile, siz)

    lector = None
    base_datos = 0
    pos = 0
    scod = tile_cod.scod
    for (layno, resno, compno, precno) in lista_paquetes:
        # SOP opcional
        if scod & 2:
            if pos + 6 <= len(datos) and datos[pos] == 0xFF and datos[pos + 1] == 0x91:
                pos += 6
            else:
                # marcador ausente: tolerar
                pass
        lector = LectorBitsPaquete(datos, pos)
        presente = lector.bit()
        if not presente:
            fin_cab = lector.alinear()
            if scod & 4:
                if fin_cab + 2 <= len(datos) and datos[fin_cab] == 0xFF and datos[fin_cab + 1] == 0x92:
                    fin_cab += 2
            pos = fin_cab
            continue
        comp = comps[compno]
        if resno >= len(comp['resoluciones']):
            continue
        res = comp['resoluciones'][resno]
        # cabecera del paquete
        contribuciones = []  # (cb, nbytes)
        for b in res.bandas:
            if not b.precincts:
                continue
            if precno >= len(b.precincts):
                raise JpxError('precinto %d fuera de banda' % precno)
            pb = b.precincts[precno]
            for idx, cb in enumerate(pb.cblks):
                if cb.ancho <= 0 or cb.alto <= 0:
                    continue
                if not cb.first_included:
                    incluido = pb.incltree.decodificar(lector, idx % pb.cw if pb.cw else 0,
                                                        idx // pb.cw if pb.cw else 0,
                                                        layno + 1)
                else:
                    incluido = bool(lector.bit())
                if not incluido:
                    continue
                if not cb.first_included:
                    cb.first_included = True
                    zbp = pb.imsbtree.valor_exacto(lector, idx % pb.cw if pb.cw else 0,
                                                   idx // pb.cw if pb.cw else 0)
                    # OpenJPEG: cblk->numbps = band->numbps + 1 - i, donde i
                    # es el valor de parada del bucle (value+1); nuestro
                    # valor_exacto devuelve i, así que:
                    cb.numbps = b.numbps - zbp + 1
                    if cb.numbps < 0:
                        cb.numbps = 0
                    cb.numlenbits = 3
                npasses = _leer_numpasses(lector)
                incremento = _leer_comacode(lector)
                cb.numlenbits += incremento
                # Asignar segmentos al estilo de OpenJPEG
                restantes = npasses
                while restantes > 0:
                    if not cb.segmentos:
                        seg = {'maxpasses': _maxpasses_seg(cod.cblksty, True),
                               'numpasses': 0, 'newpasses': 0,
                               'newlen': 0, 'datos': bytearray()}
                        cb.segmentos.append(seg)
                    seg = cb.segmentos[-1]
                    if seg['numpasses'] + seg['newpasses'] >= seg['maxpasses']:
                        seg = {'maxpasses': _maxpasses_seg(cod.cblksty, False,
                                                           seg['maxpasses']),
                               'numpasses': 0, 'newpasses': 0,
                               'newlen': 0, 'datos': bytearray()}
                        cb.segmentos.append(seg)
                    cupo = seg['maxpasses'] - seg['numpasses'] - seg['newpasses']
                    if cupo <= 0:
                        continue
                    tomar = min(cupo, restantes)
                    seg['newpasses'] += tomar
                    restantes -= tomar
                    # longitud del segmento (bit_number = numlenbits + floorlog2(newpasses))
                    nbits = cb.numlenbits + _floorlog2(max(1, seg['newpasses']))
                    if nbits > 32:
                        raise JpxError('longitud de codeblock con %d bits' % nbits)
                    seg['newlen'] = lector.bits(nbits)
                    if seg['newlen'] > 0:
                        contribuciones.append((cb, seg, seg['newlen']))
                    if restantes > 0:
                        # nuevo segmento para el resto (raro con estilo 0)
                        continue
        fin_cab = lector.alinear()
        if scod & 4:
            if fin_cab + 2 <= len(datos) and datos[fin_cab] == 0xFF and datos[fin_cab + 1] == 0x92:
                fin_cab += 2
        pos_datos = fin_cab
        total = sum(c[2] for c in contribuciones)
        if pos_datos + total > len(datos):
            # tolerar truncamiento con relleno de ceros? Mejor error claro
            raise JpxError('paquete sin bytes suficientes (necesita %d, quedan %d)'
                           % (total, len(datos) - pos_datos))
        p = pos_datos
        for cb, seg, nbytes in contribuciones:
            trozo = bytes(datos[p:p + nbytes])
            seg['datos'].extend(trozo)
            seg['numpasses'] += seg['newpasses']
            seg['newpasses'] = 0
            p += nbytes
        pos = pos_datos + total
    return comps, pos


def _floorlog2(x):
    if x <= 0:
        return 0
    return x.bit_length() - 1


def _maxpasses_seg(cblksty, first, prev_max=None):
    if cblksty & 0x04:  # TERMALL
        return 1
    if cblksty & 0x01:  # LAZY/BYPASS
        if first:
            return 10
        return 2 if prev_max in (1, 10) else 1
    return 109


def _leer_numpasses(lector):
    if lector.bit() == 0:
        return 1
    if lector.bit() == 0:
        return 2
    n = lector.bits(2)
    if n != 3:
        return 3 + n
    n = lector.bits(5)
    if n != 31:
        return 6 + n
    return 37 + lector.bits(7)


def _leer_comacode(lector):
    n = 0
    while lector.bit():
        n += 1
        if n > 64:
            raise JpxError('código de coma absurdo')
    return n


def _orden_paquetes(comps, capas, orden, tile, siz):
    """Lista ordenada de (layno, resno, compno, precno) para LRCP/RLCP/RPCL/PCRL/CPRL."""
    if orden == 0:  # LRCP
        return [(l, r, c, p)
                for l in range(capas)
                for r in range(max(len(co['resoluciones']) for co in comps))
                for c, co in enumerate(comps)
                if r < len(co['resoluciones'])
                for p in range(co['resoluciones'][r].pw * co['resoluciones'][r].ph)]
    if orden == 1:  # RLCP
        out = []
        for r in range(max(len(co['resoluciones']) for co in comps)):
            for l in range(capas):
                for c, co in enumerate(comps):
                    if r < len(co['resoluciones']):
                        nr = co['resoluciones'][r].pw * co['resoluciones'][r].ph
                        for p in range(nr):
                            out.append((l, r, c, p))
        return out
    # RPCL/PCRL/CPRL: ordenar por coordenadas de referencia del precinto
    items = []
    for c, co in enumerate(comps):
        dx, dy = co['dx'], co['dy']
        for r, res in enumerate(co['resoluciones']):
            lev = res.level_no
            if res.pw == 0 or res.ph == 0:
                continue
            tl_x = _floordivpow2(res.x0, res.pdx) << res.pdx
            tl_y = _floordivpow2(res.y0, res.pdy) << res.pdy
            psize_x = 1 << res.pdx
            psize_y = 1 << res.pdy
            for p in range(res.pw * res.ph):
                px = p % res.pw
                py = p // res.pw
                # coordenada de referencia (grid de imagen) del origen del precinto
                rx = ((tl_x + px * psize_x) << lev) * dx
                ry = ((tl_y + py * psize_y) << lev) * dy
                for l in range(capas):
                    items.append(((r, ry, rx, c, l, p), (l, r, c, p)))
    if orden == 2:   # RPCL
        items.sort(key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3], kv[0][4]))
    elif orden == 3:  # PCRL
        items.sort(key=lambda kv: (kv[0][1], kv[0][2], kv[0][3], kv[0][0], kv[0][4]))
    elif orden == 4:  # CPRL
        items.sort(key=lambda kv: (kv[0][3], kv[0][1], kv[0][2], kv[0][0], kv[0][4]))
    else:
        raise JpxError('orden de progresión desconocido %d' % orden)
    return [it[1] for it in items]


# ---------------------------------------------------------------------------
# EBCOT: decodificación de un code-block (tres pasadas, 19 contextos)
# ---------------------------------------------------------------------------

def _clamp_idx(i, lo, hi):
    return lo if i < lo else (hi if i > hi else i)


def _ctx_zc(sig, x, y, w, h, orient):
    # vecinos: O, E, N, S, diagonales (no sombrear el parámetro h)
    hh = h
    def g(xx, yy):
        if 0 <= xx < w and 0 <= yy < hh:
            return sig[yy * w + xx]
        return 0
    hn = g(x - 1, y) + g(x + 1, y)
    vn = g(x, y - 1) + g(x, y + 1)
    d = g(x - 1, y - 1) + g(x + 1, y - 1) + g(x - 1, y + 1) + g(x + 1, y + 1)
    if orient == 1:  # HL: OpenJPEG usa h/v intercambiados en su LUT
        hn, vn = vn, hn
    if orient == 3:  # HH
        hv = hn + vn
        if d == 0:
            n = 0 if hv == 0 else (1 if hv == 1 else 2)
        elif d == 1:
            n = 3 if hv == 0 else (4 if hv == 1 else 5)
        elif d == 2:
            n = 6 if hv == 0 else 7
        else:
            n = 8
        return n
    if hn == 0:
        if vn == 0:
            n = 0 if d == 0 else (1 if d == 1 else 2)
        elif vn == 1:
            n = 3
        else:
            n = 4
    elif hn == 1:
        if vn == 0:
            n = 5 if d == 0 else 6
        else:
            n = 7
    else:
        n = 8
    return n


def _ctx_signo(sig, neg, x, y, w, h):
    """Devuelve (ctx 9..13, xor) para codificación de signo."""
    def g(xx, yy):
        if 0 <= xx < w and 0 <= yy < h:
            i = yy * w + xx
            if sig[i]:
                return 1 if not neg[i] else -1
        return 0
    # horizontal: E y W; vertical: N y S
    pe = 1 if g(x + 1, y) > 0 else 0
    ne = 1 if g(x + 1, y) < 0 else 0
    pw = 1 if g(x - 1, y) > 0 else 0
    nw = 1 if g(x - 1, y) < 0 else 0
    pn = 1 if g(x, y - 1) > 0 else 0
    nn = 1 if g(x, y - 1) < 0 else 0
    ps = 1 if g(x, y + 1) > 0 else 0
    ns = 1 if g(x, y + 1) < 0 else 0
    hc = min(pe + pw, 1) - min(ne + nw, 1)
    vc = min(pn + ps, 1) - min(nn + ns, 1)
    if hc == 0 and vc == 0:
        return 9, 0
    xor = 0 if (hc > 0 or (hc == 0 and vc > 0)) else 1
    hcn = -hc if hc < 0 else hc
    vcn = -vc if hc < 0 else vc
    if hcn == 0:
        # hc=0, vc !=0
        return 10, xor
    if vcn == -1:
        return 11, xor
    if vcn == 0:
        return 12, xor
    return 13, xor


def _ctx_mag(sig, refinado, x, y, w, h):
    if refinado[y * w + x]:
        return 16
    for dy in (-1, 0, 1):
        yy = y + dy
        if yy < 0 or yy >= h:
            continue
        base = yy * w
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            xx = x + dx
            if 0 <= xx < w and sig[base + xx]:
                return 15
    return 14


def _tiene_vecino_sig(sig, x, y, w, h):
    for dy in (-1, 0, 1):
        yy = y + dy
        if yy < 0 or yy >= h:
            continue
        base = yy * w
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            xx = x + dx
            if 0 <= xx < w and sig[base + xx]:
                return True
    return False


def _decodificar_codeblock(cb, banda, cod):
    """Decodifica un code-block y devuelve (w, h, lista de coeficientes enteros).

    Reconstruye la magnitud en enteros (bits de EBCOT) y el signo.  Para 9/7
    el llamador multiplica por (|q|+0.5)*paso; para 5/3 el coeficiente es q.
    """
    w, h = cb.ancho, cb.alto
    if w <= 0 or h <= 0:
        return w, h, [], []
    n = w * h
    if cb.numbps <= 0 or not cb.segmentos:
        return w, h, [0] * n, [0] * n
    total_passes = sum(s['numpasses'] for s in cb.segmentos)
    if total_passes <= 0:
        return w, h, [0] * n, [0] * n
    orient = banda.indice  # 0 LL, 1 HL, 2 LH, 3 HH
    cblksty = cod.cblksty
    vsc = bool(cblksty & 0x08)  # VSC (bit 3)
    reset = bool(cblksty & 0x02)
    segsym = bool(cblksty & 0x20)
    termall = bool(cblksty & 0x04)
    sig = bytearray(n)
    neg = bytearray(n)
    visitado = bytearray(n)   # PI: procesado en SPP de este plano
    refinado = bytearray(n)   # MU: refinado alguna vez
    mag = [0] * n
    offset = [0] * n  # representación OpenJPEG: data = signo*(2*mag + offset)
    datos = cb.datos_concatenados
    # Segmentos: sin TERMALL/LAZY hay un solo MQ continuo; con terminación
    # cada segmento reinicia el decodificador (estado 0 de MQ).
    segs = cb.segmentos
    # Reconstruir la secuencia de pasadas: pasada 0 = limpieza del plano numbps-1;
    # luego SPP, MRP, limpieza por cada plano inferior.
    # Segmentamos los datos por segmento; el número de pasadas por segmento
    # determina cuándo reiniciar MQ si TERMALL.
    pasadas = []
    for seg in segs:
        for _ in range(seg['numpasses']):
            pasadas.append((id(seg), seg))
    # Si no hay terminación por pasada, todos los segmentos comparten MQ solo
    # cuando no son TERMALL; en estilo 0 hay un único segmento.
    total_planos = cb.numbps
    num_pasadas_esperadas = 1 + 3 * (total_planos - 1) if total_planos > 0 else 0
    # Decodificador MQ: un buffer por segmento si hay TERMALL, si no uno solo
    # con todos los bytes.
    if termall or len(segs) > 1:
        # Inicializar un MQ por segmento y consumir pasadas en orden.
        mq_cola = []
        for seg in segs:
            if seg['numpasses'] > 0:
                mq_cola.append((MQDecoder(bytes(seg['datos'])), seg['numpasses']))
        def siguiente_mq():
            return mq_cola.pop(0) if mq_cola else None
        mq_actual, restantes_mq = MQDecoder(datos), total_passes
        # Para TERMALL real: un MQ por segmento; usamos cola.
        if termall:
            mq_actual, restantes_mq = (mq_cola[0] if mq_cola else (MQDecoder(b''), 0))
            idx_mq = 1 if mq_cola else 0
        else:
            idx_mq = 0
    else:
        mq_actual = MQDecoder(datos)
        restantes_mq = total_passes
        mq_cola = None
        idx_mq = 0

    plano = cb.numbps - 1
    # pasada 0: limpieza; luego pasada%3: 1=SPP,2=MRP,0=limpieza
    for t in range(total_passes):
        if mq_cola is not None and termall:
            # cambiar de MQ al terminar las pasadas del segmento actual
            if restantes_mq <= 0:
                if idx_mq < len(mq_cola):
                    mq_actual, restantes_mq = mq_cola[idx_mq]
                    if reset:
                        mq_actual.reiniciar_contextos()
                    idx_mq += 1
                else:
                    mq_actual = MQDecoder(b'')
                    restantes_mq = 10**9
        restantes_mq -= 1
        tipo = 0 if t == 0 else (t % 3)
        if t == 0:
            tipo = 0
            plano = cb.numbps - 1
        else:
            # t=1: SPP plano-1; t=2: MRP plano-1; t=3: limpieza plano-1...
            tipo = t % 3  # 1 SPP, 2 MRP, 0 limpieza
            if tipo == 1 and t > 1:
                pass
            # plano: para t>=1: numbps - 1 - ((t+2)//3)? comprobar:
            # t=1 -> numbps-2 (plano inferior); t=2 -> numbps-2; t=3 -> numbps-2
            # t=4 -> numbps-3
        if t > 0:
            plano = cb.numbps - 1 - ((t + 2) // 3)
        if plano < 0:
            break
        bit = 1 << plano
        if tipo == 1:
            _pasada_spp(sig, neg, visitado, refinado, mag, mq_actual, w, h,
                        orient, bit, vsc, offset)
        elif tipo == 2:
            _pasada_mrp(sig, neg, visitado, refinado, mag, mq_actual, w, h,
                        bit, offset)
        else:
            _pasada_limpieza(sig, neg, visitado, refinado, mag, mq_actual, w, h,
                             orient, bit, vsc, segsym, offset)
            # tras limpieza, limpiar visitado
            for i in range(n):
                visitado[i] = 0
        if reset:
            mq_actual.reiniciar_contextos()
    # Si TERMALL/segmentos múltiples y no se consumieron todos los MQ,
    # el bucle anterior ya avanza por pasadas según restantes; suficiente para
    # el caso habitual de un segmento.
    vals = [0] * n
    offs = [0] * n
    for i in range(n):
        if sig[i]:
            vals[i] = -mag[i] if neg[i] else mag[i]
            offs[i] = offset[i]
    return w, h, vals, offs


def _pasada_spp(sig, neg, visitado, refinado, mag, mq, w, h, orient, bit, vsc, offset=None):
    # orden por columnas (stripes de 4 filas); por compatibilidad con OpenJPEG:
    # stripes de 4 filas, dentro de cada stripe columnas y las filas del stripe.
    for k in range(0, h, 4):
        filas = min(4, h - k)
        for x in range(w):
            for j in range(filas):
                y = k + j
                i = y * w + x
                if sig[i] or visitado[i]:
                    continue
                if not _tiene_vecino_sig(sig, x, y, w, h):
                    continue
                ctx = _ctx_zc(sig, x, y, w, h, orient)
                v = mq.decodificar(ctx)
                if v:
                    c, xor = _ctx_signo(sig, neg, x, y, w, h)
                    s = mq.decodificar(c) ^ xor
                    sig[i] = 1
                    neg[i] = s
                    mag[i] = bit
                    if offset is not None:
                        offset[i] = bit
                visitado[i] = 1


def _pasada_mrp(sig, neg, visitado, refinado, mag, mq, w, h, bit, offset=None):
    for k in range(0, h, 4):
        filas = min(4, h - k)
        for x in range(w):
            for j in range(filas):
                y = k + j
                i = y * w + x
                if not sig[i] or visitado[i]:
                    continue
                ctx = _ctx_mag(sig, refinado, x, y, w, h)
                v = mq.decodificar(ctx)
                if v:
                    mag[i] += bit
                if offset is not None:
                    offset[i] = bit
                refinado[i] = 1


def _pasada_limpieza(sig, neg, visitado, refinado, mag, mq, w, h, orient,
                     bit, vsc, segsym, offset=None):
    for k in range(0, h, 4):
        filas = min(4, h - k)
        if filas == 4 and w > 0:
            # modo de agregación (run mode) por columna
            for x in range(w):
                i0 = k * w + x
                i1 = (k + 1) * w + x
                i2 = (k + 2) * w + x
                i3 = (k + 3) * w + x
                indices = (i0, i1, i2, i3)
                # condición: los cuatro sin significar ni visitar y sin vecinos sig
                libre = True
                for yy in range(k, k + 4):
                    i = yy * w + x
                    if sig[i] or visitado[i]:
                        libre = False
                        break
                    if _tiene_vecino_sig(sig, x, yy, w, h):
                        libre = False
                        break
                if libre:
                    if mq.decodificar(17) == 0:
                        continue
                    # longitud de corrida de 2 bits en contexto UNI
                    rl = (mq.decodificar(18) << 1) | mq.decodificar(18)
                    for j in range(rl, 4):
                        y = k + j
                        i = y * w + x
                        if j == rl:
                            c, xor = _ctx_signo(sig, neg, x, y, w, h)
                            s = mq.decodificar(c) ^ xor
                            sig[i] = 1
                            neg[i] = s
                            mag[i] = bit
                            if offset is not None:
                                offset[i] = bit
                        else:
                            ctx = _ctx_zc(sig, x, y, w, h, orient)
                            if mq.decodificar(ctx):
                                c, xor = _ctx_signo(sig, neg, x, y, w, h)
                                s = mq.decodificar(c) ^ xor
                                sig[i] = 1
                                neg[i] = s
                                mag[i] = bit
                                if offset is not None:
                                    offset[i] = bit
                    continue
                # columna no agregada: procesar fila a fila
                for j in range(4):
                    _limpieza_muestra(sig, neg, visitado, mag, mq, w, h,
                                      orient, bit, x, k + j, vsc, offset)
        else:
            for x in range(w):
                for j in range(filas):
                    _limpieza_muestra(sig, neg, visitado, mag, mq, w, h,
                                      orient, bit, x, k + j, vsc, offset)
    if segsym:
        # 4 bits de símbolo de segmentación (0x0A) en contexto UNI (18)
        v = 0
        for _ in range(4):
            v = (v << 1) | mq.decodificar(18)


def _limpieza_muestra(sig, neg, visitado, mag, mq, w, h, orient, bit, x, y, vsc, offset=None):
    i = y * w + x
    if sig[i] or visitado[i]:
        return
    ctx = _ctx_zc(sig, x, y, w, h, orient)
    if mq.decodificar(ctx):
        c, xor = _ctx_signo(sig, neg, x, y, w, h)
        s = mq.decodificar(c) ^ xor
        sig[i] = 1
        neg[i] = s
        mag[i] = bit
        if offset is not None:
            offset[i] = bit


# ---------------------------------------------------------------------------
# Transformada wavelet inversa 5/3 (entera) y 9/7 (real)
# ---------------------------------------------------------------------------

def _inv53_1d(low, high, x0):
    """Inversa 1D 5/3 de una señal cuyo origen absoluto es ``x0``.

    ``low`` son muestras en coordenadas pares absolutas (2k), ``high`` en
    impares (2k+1); el número de unas y otras se deduce de sus longitudes.
    Devuelve la señal reconstruida de longitud len(low)+len(high).
    """
    sn = len(low)
    dn = len(high)
    n = sn + dn
    if n <= 1:
        if n == 1 and (x0 & 1):
            # caso OpenJPEG cas1 con un solo elemento: divide entre 2
            v = (low[0] if sn else high[0])
            return [int(v / 2) if v >= 0 else -((-v) // 2)]
        return [low[0] if sn else high[0]]
    # Reconstruir en un array intercalado de longitud n: S en posiciones pares
    # de coordenadas absolutas (paridad 0), D en impares.
    # S = low, D = high
    S = list(low)
    D = list(high)
    cas = x0 & 1
    # En OpenJPEG, a = 0 si cas=0 (low en posiciones pares); a=1 si cas=1
    # (low en posiciones impares). Usamos lifting directo con extensión
    # simétrica/clamp equivalente a los macros OPJ_S_/OPJ_D_.
    if cas == 0:
        # low = S (ln=sn), high = D (ln=dn)
        if n > 1:
            # actualizar low usando vecinos high clamp
            for i in range(sn):
                dl = D[0] if i == 0 else D[i - 1]
                dr = D[dn - 1] if i >= dn else D[i]
                S[i] -= (dl + dr + 2) >> 2
            for i in range(dn):
                sl = S[i]
                sr = S[sn - 1] if i + 1 >= sn else S[i + 1]
                D[i] += (sl + sr) >> 1
        out = [0] * n
        for i in range(sn):
            out[2 * i] = S[i]
        for i in range(dn):
            if 2 * i + 1 < n:
                out[2 * i + 1] = D[i]
        return out
    # cas == 1: el origen es impar; low está en coordenadas pares absolutas pero
    # la señal empieza en posición impar => low ocupa posiciones impares de la
    # salida y high las pares.  Traducimos las fórmulas de opj_dwt_decode_1_.
    # En OpenJPEG: S (posiciones pares de salida) = high, D (impares) = low.
    S = list(high)   # posiciones pares de salida
    D = list(low)    # posiciones impares de salida
    sn2 = len(S)
    dn2 = len(D)
    # sn=dn2? En las macros OPJ_SS_ usa límites dn (longitud de S?) Revisemos:
    # fórmulas cas1:
    #   D(i) -= (SS(i)+SS(i+1)+2)>>2, i<dn2? Donde OPJ_SS_ indexa S con límite dn?
    # El bucle es para i in 0..sn? En opj_dwt_decode_1_:
    #   for i=0; i<sn; i++ D(i) ... ; for i=0; i<dn; i++ S(i) ...
    # con sn = longitud de una banda (según paridad).  Para cas1, sn es la
    # longitud de la banda 'low' original? OpenJPEG asigna sn a la banda LL
    # (low) y dn=n-sn.  En su layout cas1: D=low (longitud sn), S=high (dn).
    # Traducimos literalmente con sn_low=sn, dn_high=dn y sus clamps.
    sn_low = sn
    dn_high = dn
    # OPJ_D(i) = lower en posiciones impares (len sn_low)
    # OPJ_S(i) = high en posiciones pares (len dn_high)
    # macros: OPJ_SS_(i) = S_[clamp(i,0,dn-1)] pero dn en macros es len D?
    # Usaremos la versión de dos pasadas, más clara y equivalente:
    # 1) low (posiciones impares) -= (high_left + high_right + 2)>>2
    L = list(low)
    H = list(high)
    # posiciones de salida: high en 2j (j=0..dn_high-1); low en 2j+1 (j=0..sn_low-1)
    # actualizar L[j] con H[j] (izquierda) y H[j+1] (derecha) clamp
    for j in range(sn_low):
        hl = H[_clamp_idx(j, 0, dn_high - 1)]
        hr = H[_clamp_idx(j + 1, 0, dn_high - 1)]
        L[j] -= (hl + hr + 2) >> 2
    # actualizar H[j] con L[j-1] (izq) y L[j] (der) clamp
    for j in range(dn_high):
        ll = L[_clamp_idx(j - 1, 0, sn_low - 1)]
        lr = L[_clamp_idx(j, 0, sn_low - 1)]
        H[j] += (ll + lr) >> 1
    out = [0] * n
    for j in range(dn_high):
        if 2 * j < n:
            out[2 * j] = H[j]
    for j in range(sn_low):
        if 2 * j + 1 < n:
            out[2 * j + 1] = L[j]
    return out


def _inv97_1d(low, high, x0):
    """Inversa 1D 9/7 (OpenJPEG, dos_invK incluido) con origen absoluto ``x0``."""
    sn = len(low)
    dn = len(high)
    nl, nh = sn, dn
    n = nl + nh
    if n <= 1:
        if n == 1:
            return [float(low[0] if nl else high[0])]
        return []
    cas = x0 & 1
    # Intercalar en el array de salida: low en paridad cas, high en 1-cas;
    # OpenJPEG wavelet posiciones: low en cas+2i, high en (1-cas)+2i.
    arr = [0.0] * n
    for i in range(nl):
        pos = cas + 2 * i
        if pos < n:
            arr[pos] = float(low[i])
    for i in range(nh):
        pos = (1 - cas) + 2 * i
        if pos < n:
            arr[pos] = float(high[i])
    a = cas          # paridad de low
    b = 1 - cas      # paridad de high
    K = 1.230174105
    two_invK = 1.625732422
    alpha = -1.586134342
    beta = -0.052980118
    gamma = 0.882911075
    delta = 0.443506852
    # paso 1: escalar low por K y high por two_invK
    for i in range(nl):
        pos = a + 2 * i
        if pos < n:
            arr[pos] *= K
    for i in range(nh):
        pos = b + 2 * i
        if pos < n:
            arr[pos] *= two_invK

    def step2(p_target, count_target, p_neighbor_count, m, c):
        # Traduce opj_v8dwt_decode_step2:
        # target i: pos = p_target + 2*i; vecinos en pos-1 y pos+1 (con
        # extensión simétrica en los bordes).  m limita el tramo interior y
        # deja el último fuera si m = count_target-1.
        imax = min(count_target, m)
        for i in range(imax):
            pos = p_target + 2 * i
            if i == 0:
                if p_target == 0:
                    left = 1 if n > 1 else 0
                    right = 1 if n > 1 else 0
                else:
                    left = 0
                    right = 2 if n > 2 else 0
            else:
                left = pos - 1
                right = pos + 1 if pos + 1 < n else pos - 1
            if left < 0 or left >= n:
                left = right if 0 <= right < n else pos
            if right < 0 or right >= n:
                right = left
            arr[pos] += (arr[left] + arr[right]) * c
        if m < count_target:
            # último objetivo: un solo vecino (duplicado), como el bloque
            # `if (m < end)` de opj_v8dwt_decode_step2
            i = count_target - 1
            pos = p_target + 2 * i
            if i > 0:
                neigh = pos - 1 if pos - 1 >= 0 else pos
            else:
                # i==0: vecino inicial de la paridad opuesta (OPJ: fl)
                neigh = (1 - p_target) if (1 - p_target) < n else pos
            arr[pos] += arr[neigh] * (2.0 * c)

    # Pasos equivalentes a las cuatro llamadas de opj_v8dwt_decode:
    # 1) actualizar low con high usando -delta
    if nl > 0:
        m1 = min(nl, nh) if cas == 0 else min(nl, nh + 0)
        # OpenJPEG: m = min(sn, dn - a) donde a=cas
        m1 = min(nl, nh - a)
        if m1 < 0:
            m1 = 0
        # Si m1 == nl-1 se activa caso especial; en general el bucle cubre nl.
        step2(a, nl, nh, m1, -delta)
    # 2) actualizar high con low usando -gamma
    if nh > 0:
        m2 = min(nh, nl - b)
        if m2 < 0:
            m2 = 0
        step2(b, nh, nl, m2, -gamma)
    # 3) actualizar low con high usando -beta
    if nl > 0:
        m3 = min(nl, nh - a)
        if m3 < 0:
            m3 = 0
        step2(a, nl, nh, m3, -beta)
    # 4) actualizar high con low usando -alpha
    if nh > 0:
        m4 = min(nh, nl - b)
        if m4 < 0:
            m4 = 0
        step2(b, nh, nl, m4, -alpha)
    return arr


def _reconstruir_componente(comp, tcx0, tcy0, tcx1, tcy1, nres, datos_banda):
    """Inversa DWT 2D sobre las bandas de una componente de un tile.

    ``datos_banda[(r, indice)]`` = {'matriz': filas}.  El orden inverso al
    codificador es: primero horizontal (pares LL/HL y LH/HH) y después
    vertical, usando ``cas = res.x0&1`` / ``res.y0&1`` como OpenJPEG.
    """
    cod = comp['cod']
    reversible = (cod.transformada == 1)
    res0 = comp['resoluciones'][0]
    info_ll = datos_banda.get((0, 0))
    actual = info_ll['matriz'] if info_ll is not None else \
        [[0] * res0.ancho for _ in range(res0.alto)]

    def ajustar(matriz, alto, ancho):
        if matriz is None:
            return [[0] * ancho for _ in range(alto)]
        if len(matriz) == alto and all(len(f) == ancho for f in matriz):
            return matriz
        out = [[0] * ancho for _ in range(alto)]
        for y in range(min(alto, len(matriz))):
            fil = matriz[y]
            for x in range(min(ancho, len(fil))):
                out[y][x] = fil[x]
        return out

    def inv1(low, high, cas):
        if reversible:
            return _inv53_1d(low, high, cas)
        return _inv97_1d(low, high, cas)

    for r in range(1, nres):
        res_prev = comp['resoluciones'][r - 1]
        res = comp['resoluciones'][r]
        bHL = datos_banda.get((r, 1))
        bLH = datos_banda.get((r, 2))
        bHH = datos_banda.get((r, 3))
        h_low_y = res_prev.alto
        h_high_y = res.alto - h_low_y
        w_low_x = res_prev.ancho
        w_high_x = res.ancho - w_low_x
        cas_x = res.x0 & 1
        cas_y = res.y0 & 1
        actual = ajustar(actual, h_low_y, w_low_x)
        MH_L = ajustar(bHL['matriz'] if bHL else None, h_low_y, w_high_x)
        MH_H = ajustar(bLH['matriz'] if bLH else None, h_high_y, w_low_x)
        MHH = ajustar(bHH['matriz'] if bHH else None, h_high_y, w_high_x)
        # Horizontal: T = inv(LL, HL) filas de y baja; B = inv(LH, HH)
        T = []
        for y in range(h_low_y):
            T.append(inv1(list(actual[y]), list(MH_L[y]), cas_x))
        B = []
        for y in range(h_high_y):
            B.append(inv1(list(MH_H[y]), list(MHH[y]), cas_x))
        # Vertical: por columnas
        out = [[0] * res.ancho for _ in range(res.alto)]
        for x in range(res.ancho):
            lowcol = [T[y][x] if x < len(T[y]) else 0 for y in range(h_low_y)]
            highcol = [B[y][x] if x < len(B[y]) else 0 for y in range(h_high_y)]
            col = inv1(lowcol, highcol, cas_y)
            for y in range(min(res.alto, len(col))):
                out[y][x] = col[y]
        actual = out
    return actual


# ---------------------------------------------------------------------------
# Decodificación completa
# ---------------------------------------------------------------------------

@dataclass
class ResultadoJPX:
    ancho: int = 0
    alto: int = 0
    ncomp: int = 0
    bpc: int = 8
    firmado: bool = False
    componentes: list = field(default_factory=list)
    datos: bytes = b''
    pixeles: bytes = b''
    espacio_color: str | None = None
    colr: dict | None = None
    contenedor: str = 'j2k'
    capas: int = 1
    transformada: int = 1
    tiles: int = 1
    advertencias: list = field(default_factory=list)
    info: InfoJPX | None = None


def normalizar_parametros(params):
    """Normaliza ``/DecodeParms`` de JPXDecode (dict con o sin ``/``)."""
    out = {}
    if params is None:
        return out
    if not isinstance(params, dict):
        return out
    for k, v in params.items():
        if isinstance(k, bytes):
            k = k.decode('latin-1')
        k = str(k)
        if k.startswith('/'):
            k = k[1:]
        if isinstance(v, (bytes, bytearray)):
            try:
                v = v.decode('latin-1')
            except Exception:
                pass
        out[k] = v
    return out


def inspeccionar_jpx(datos):
    """Devuelve ``InfoJPX`` con cajas y un resumen de cabeceras del codestream."""
    cs_bytes, info = extraer_codestream(datos)
    cs = parsear_codestream(cs_bytes)
    info.codestream = cs_bytes
    # resumen serializable
    info.resumen = {
        'siz': cs.siz,
        'cod': cs.cod.__dict__ if cs.cod else None,
        'qcd': cs.qcd,
        'tiles': len(cs.tiles),
        'tile_indices': list(cs.orden_tiles),
        'advertencias': list(cs.advertencias),
    }
    return info


def _empaquetar_datos(comps_val, ancho, alto, bpc, firmado, ncomp,
                      dxs=None, dys=None):
    """Entrelaza componentes (upsampling nearest si hay submuestreo) y empaqueta."""
    out = bytearray()
    if bpc <= 8:
        for y in range(alto):
            for x in range(ancho):
                for c in range(ncomp):
                    pl = comps_val[c]
                    dx = dxs[c] if dxs else 1
                    dy = dys[c] if dys else 1
                    xx = x // dx if dx > 1 else x
                    yy = y // dy if dy > 1 else y
                    # las componentes pueden tener distinto tamaño; recortar
                    if yy >= len(pl):
                        yy = len(pl) - 1
                    fila = pl[yy] if pl else []
                    if xx >= len(fila):
                        xx = len(fila) - 1 if fila else 0
                    v = fila[xx] if fila else 0
                    v = int(v)
                    if v < 0:
                        v += 256
                    out.append(v & 0xFF)
    else:
        for y in range(alto):
            for x in range(ancho):
                for c in range(ncomp):
                    pl = comps_val[c]
                    dx = dxs[c] if dxs else 1
                    dy = dys[c] if dys else 1
                    xx = x // dx if dx > 1 else x
                    yy = y // dy if dy > 1 else y
                    if yy >= len(pl):
                        yy = len(pl) - 1
                    fila = pl[yy] if pl else []
                    if xx >= len(fila):
                        xx = len(fila) - 1 if fila else 0
                    v = int(fila[xx]) if fila else 0
                    out.append((v >> 8) & 0xFF)
                    out.append(v & 0xFF)
    return bytes(out)


def decodificar_jpx(datos, decode_parms=None, *, max_pixeles=None,
                     max_muestras=None):
    """Decodifica un JP2/JPX/J2K a ``ResultadoJPX``.

    - ``decode_parms`` se acepta por compatibilidad con PDF; no se requiere.
    - ``max_pixeles`` / ``max_muestras`` limitan el tamaño (por defecto
      256 M de muestras) para evitar bombas de memoria.
    - Lanza ``JpxError``/``JpxNoSoportado`` ante datos inválidos o features
      fuera del subconjunto implementado.
    """
    cs_bytes, info = extraer_codestream(datos)
    cs = parsear_codestream(cs_bytes)
    siz = cs.siz
    cod0 = cs.cod
    ncomp = siz['csiz']
    advertencias = list(cs.advertencias)
    # dimensiones de imagen por componente
    comp_info = siz['comps']
    ancho_ref = siz['xsiz'] - siz['xosiz']
    alto_ref = siz['ysiz'] - siz['yosiz']
    if ancho_ref <= 0 or alto_ref <= 0:
        raise JpxError('imagen con dimensiones nulas')
    # Límite de memoria
    total_est = sum((_ceil_div(siz['xsiz'], c.xrsiz) - _ceil_div(siz['xosiz'], c.xrsiz)) *
                    (_ceil_div(siz['ysiz'], c.yrsiz) - _ceil_div(siz['yosiz'], c.yrsiz))
                    for c in comp_info)
    if max_muestras is None:
        max_muestras = max_pixeles * ncomp if max_pixeles else 256 * 1024 * 1024
    if max_pixeles and ancho_ref * alto_ref > max_pixeles:
        raise JpxError('JPX: imagen %dx%d supera max_pixeles=%d'
                       % (ancho_ref, alto_ref, max_pixeles))
    if total_est > max_muestras:
        raise JpxError('JPX: %d muestras superan el límite %d'
                       % (total_est, max_muestras))

    # Preparar salida por componente a nivel de imagen completa (en coords de
    # muestra de cada componente, sin desplazamiento DC aún).
    dims_comp = []
    for c in comp_info:
        cw = _ceil_div(siz['xsiz'], c.xrsiz) - _ceil_div(siz['xosiz'], c.xrsiz)
        ch = _ceil_div(siz['ysiz'], c.yrsiz) - _ceil_div(siz['yosiz'], c.yrsiz)
        dims_comp.append((max(0, cw), max(0, ch)))
    plane = []
    for c in comp_info:
        cw, ch = dims_comp[comp_info.index(c)]
        plane.append([[0] * cw for _ in range(ch)])
    orig_comp = []
    for ci in range(ncomp):
        orig_comp.append((_ceil_div(siz['xosiz'], comp_info[ci].xrsiz),
                          _ceil_div(siz['yosiz'], comp_info[ci].yrsiz)))

    transformada_global = cod0.transformada
    mct_global = cod0.mct
    for isot in cs.orden_tiles:
        tile = cs.tiles[isot]
        if tile.x1 <= tile.x0 or tile.y1 <= tile.y0:
            continue
        comps, consumidos = _construir_tile(cs, tile, info)
        # Decodificar cada componente: EBCOT -> dequant -> DWT
        nres_tile = cs.cod.nres
        for ci, comp in enumerate(comps):
            cod = comp['cod']
            reversible = (cod.transformada == 1)
            nres = cod.nres
            # Reunir bandas y decodificar codeblocks
            datos_banda = {}
            for r, res in enumerate(comp['resoluciones']):
                for b in res.bandas:
                    alto_b, ancho_b = b.alto, b.ancho
                    if ancho_b <= 0 or alto_b <= 0:
                        continue
                    matriz = [[0] * ancho_b for _ in range(alto_b)]
                    for pb in b.precincts:
                        for cb in pb.cblks:
                            if cb.ancho <= 0 or cb.alto <= 0:
                                continue
                            w, h, vals, offs = _decodificar_codeblock(cb, b, cod)
                            ox = cb.x0 - b.x0
                            oy = cb.y0 - b.y0
                            if reversible:
                                # OpenJPEG t1 deja data = signo*(2*mag+off);
                                # el tcd reversible hace tmp/2 (truncación).
                                for yy in range(h):
                                    fila_dst = matriz[oy + yy]
                                    base = yy * w
                                    for xx in range(w):
                                        v = vals[base + xx]
                                        if v:
                                            o = offs[base + xx] or 1
                                            mag = abs(v) + (o // 2)
                                            fila_dst[ox + xx] = -mag if v < 0 else mag
                            else:
                                paso = b.pasos
                                for yy in range(h):
                                    fila_dst = matriz[oy + yy]
                                    base = yy * w
                                    for xx in range(w):
                                        v = vals[base + xx]
                                        if v:
                                            o = offs[base + xx] or 1
                                            mag = abs(v) + 0.5 * o
                                            fila_dst[ox + xx] = (mag * paso) if v > 0 else -(mag * paso)
                    datos_banda[(r, b.indice)] = {'matriz': matriz, 'banda': b}
            # Reconstrucción DWT para el tile/componente
            mat = _reconstruir_componente(comp, comp['tcx0'], comp['tcy0'],
                                          comp['tcx1'], comp['tcy1'], nres,
                                          datos_banda)
            # Colocar en la salida global desplazada por origen de componente
            offx = comp['tcx0'] - orig_comp[ci][0]
            offy = comp['tcy0'] - orig_comp[ci][1]
            cw, ch = dims_comp[ci]
            dst = plane[ci]
            for y, fila in enumerate(mat):
                gy = offy + y
                if gy < 0 or gy >= ch:
                    continue
                dstrow = dst[gy]
                for x, v in enumerate(fila):
                    gx = offx + x
                    if 0 <= gx < cw:
                        dstrow[gx] = v
        # MCT se deshace por tile en OpenJPEG antes de colocar; aquí aplicamos
        # MCT sobre las componentes del tile ya reconstruidas y sólo si el tile
        # tiene todas las componentes. Para simplificar, tomamos las matrices
        # del tile desde las componentes globales recién colocadas (válido para
        # un tile o tiles disjuntos con MCT=1).
        mct = cod0.mct if comps else 0
        if mct and ncomp >= 3:
            # Aplicar MCT inverso sobre la región del tile en plane
            tcx0 = comps[0]['tcx0']
            tcy0 = comps[0]['tcy0']
            tcx1 = comps[0]['tcx1']
            tcy1 = comps[0]['tcy1']
            offx = tcx0 - orig_comp[0][0]
            offy = tcy0 - orig_comp[0][1]
            tw = tcx1 - tcx0
            th = tcy1 - tcy0
            rev = (comps[0]['cod'].transformada == 1)
            for yy in range(th):
                gy = offy + yy
                if gy < 0 or gy >= dims_comp[0][1]:
                    continue
                for xx in range(tw):
                    gx = offx + xx
                    if gx < 0 or gx >= dims_comp[0][0]:
                        continue
                    if (gy >= len(plane[1]) or gx >= len(plane[1][gy]) or
                            gy >= len(plane[2]) or gx >= len(plane[2][gy])):
                        continue
                    yv = plane[0][gy][gx]
                    cb = plane[1][gy][gx]
                    cr = plane[2][gy][gx]
                    if rev:
                        yv = int(yv); cb = int(cb); cr = int(cr)
                        g = yv - ((cb + cr) >> 2)
                        r = cr + g
                        b = cb + g
                    else:
                        g = yv - 0.344136286 * cb - 0.714136286 * cr
                        r = yv + 1.402 * cr
                        b = yv + 1.772 * cb
                    plane[0][gy][gx] = r
                    plane[1][gy][gx] = g
                    plane[2][gy][gx] = b

    # Desplazamiento DC, redondeo y saturación por componente
    comps_val = []
    bpc_max = 8
    cualquier_firmado = False
    for ci in range(ncomp):
        ci_info = comp_info[ci]
        prec = ci_info.ssiz
        bpc_max = max(bpc_max, prec)
        cualquier_firmado = cualquier_firmado or ci_info.firmado
        rev = (comps_primera_transformada(cs, ci) == 1) if comps_available(cs) else True
        # transformada puede variar por tile; usamos la del COD global/COC
        cod_c = _cod_para(cs, ci)
        rev = (cod_c.transformada == 1)
        if ci_info.firmado:
            lo = -(1 << (prec - 1))
            hi = (1 << (prec - 1)) - 1
            shift = 0
        else:
            lo = 0
            hi = (1 << prec) - 1
            shift = 1 << (prec - 1)
        salida = []
        for fila in plane[ci]:
            if rev:
                outrow = []
                for v in fila:
                    iv = int(v) + shift
                    if iv < lo:
                        iv = lo
                    elif iv > hi:
                        iv = hi
                    outrow.append(iv)
                salida.append(outrow)
            else:
                outrow = []
                for v in fila:
                    # OpenJPEG redondea con lrintf (float a entero más cercano)
                    rv = int(round(float(v)))
                    iv = rv + shift
                    if iv < lo:
                        iv = lo
                    elif iv > hi:
                        iv = hi
                    outrow.append(iv)
                salida.append(outrow)
        comps_val.append(salida)

    # Espacio de color desde colr/ihdr o por número de componentes
    espacio = None
    colr = info.colr
    if colr and colr.get('metodo') == 1 and colr.get('enumerado') in ENUM_COLOR:
        espacio = ENUM_COLOR[colr['enumerado']]
    if espacio is None:
        espacio = {1: 'gray', 3: 'rgb', 4: 'cmyk'}.get(ncomp)
    # SYCC: conversión simple a RGB si aplica (submuestreo 1 o 2)
    if espacio == 'sycc' and ncomp >= 3:
        comps_val = _sycc_a_rgb(comps_val, comp_info)
        espacio = 'rgb'
    bpc_out = max(comp_info[i].ssiz for i in range(ncomp))
    dxs = [c.xrsiz for c in comp_info]
    dys = [c.yrsiz for c in comp_info]
    datos_salida = _empaquetar_datos(comps_val, ancho_ref, alto_ref,
                                     bpc_out, cualquier_firmado, ncomp,
                                     dxs, dys)
    res = ResultadoJPX(
        ancho=ancho_ref, alto=alto_ref, ncomp=ncomp, bpc=bpc_out,
        firmado=cualquier_firmado, componentes=comps_val,
        datos=datos_salida, pixeles=datos_salida,
        espacio_color=espacio, colr=colr, contenedor=info.contenedor,
        capas=cs.cod.capas, transformada=cs.cod.transformada,
        tiles=len(cs.tiles), advertencias=advertencias, info=info)
    if info.ihdr:
        # coherencia básica con ihdr si existe
        if (info.ihdr.get('ancho'), info.ihdr.get('alto')) != (ancho_ref, alto_ref):
            res.advertencias.append('ihdr %dx%d difiere de SIZ %dx%d'
                                    % (info.ihdr.get('ancho'), info.ihdr.get('alto'),
                                       ancho_ref, alto_ref))
    # PCLR: aplicar paleta si existe y hay una componente indexada (prototipo)
    if info.pclr and info.cmap:
        res = _aplicar_paleta(res, info, comps_val)
    return res


def comps_available(cs):
    return False


def comps_primera_transformada(cs, ci):
    return 1


def _sycc_a_rgb(comps, comp_info):
    """Convierte YCbCr(sYCC) a RGB con submuestreo nearest."""
    Y = comps[0]
    Cb = comps[1]
    Cr = comps[2]
    H = len(Y)
    W = len(Y[0]) if H else 0
    out = []
    for y in range(H):
        fy = [[], [], []]
        for x in range(W):
            yv = Y[y][x]
            # submuestreo típico 2x2
            cby = y // max(1, comp_info[1].yrsiz)
            cbx = x // max(1, comp_info[1].xrsiz)
            cry = y // max(1, comp_info[2].yrsiz)
            crx = x // max(1, comp_info[2].xrsiz)
            cb = Cb[min(cby, len(Cb) - 1)][min(cbx, len(Cb[0]) - 1)]
            cr = Cr[min(cry, len(Cr) - 1)][min(crx, len(Cr[0]) - 1)]
            # sYCC usa offset 128 en Cb/Cr y luma 0..255; Cb/Cr son unsigned
            r = yv + 1.402 * (cr - 128)
            g = yv - 0.344136 * (cb - 128) - 0.714136 * (cr - 128)
            b = yv + 1.772 * (cb - 128)
            for arr, val in zip(fy, (r, g, b)):
                arr.append(max(0, min(255, int(round(val)))))
        out.append(fy)
    # reorganizar a 3 planos
    res = [[[out[y][c][x] for x in range(W)] for y in range(H)] for c in range(3)]
    return res


def _aplicar_paleta(res, info, comps_val):
    pclr = info.pclr
    entradas = pclr['entradas']
    # caso más habitual: 1 componente índice, cmap mapea a paleta
    if not comps_val:
        return res
    idx_pl = comps_val[0]
    salida = []
    ncanales = pclr['npc']
    canales = [[] for _ in range(ncanales)]
    for fila in idx_pl:
        rowvals = []
        for v in fila:
            if 0 <= v < len(entradas):
                e = entradas[v]
                rowvals.append(e)
            else:
                rowvals.append([0] * ncanales)
        for c in range(ncanales):
            canales[c].append([r[c] if c < len(r) else 0 for r in rowvals])
    return ResultadoJPX(
        ancho=res.ancho, alto=res.alto, ncomp=ncanales,
        bpc=max(1, min(8, pclr.get('bpc', 8))), firmado=False,
        componentes=canales,
        datos=_empaquetar_datos(canales, res.ancho, res.alto,
                                max(1, min(8, pclr.get('bpc', 8))), False,
                                ncanales),
        pixeles=b'', espacio_color=res.espacio_color, colr=res.colr,
        contenedor=res.contenedor, capas=res.capas,
        transformada=res.transformada, tiles=res.tiles,
        advertencias=res.advertencias, info=info)


def decodificar(datos, **kw):
    """Alias genérico de ``decodificar_jpx``."""
    return decodificar_jpx(datos, **kw)


def leer_cabeceras(datos):
    """Devuelve el dict resumen de ``inspeccionar_jpx``."""
    return inspeccionar_jpx(datos).resumen


# ===========================================================================
# Emisor Brainfuck real (bfasm.BF + dialecto de indice.py)
# ===========================================================================
#
# Camino BF real, ejecutable en runtime sobre el stream JP2/J2K copiado a
# la cinta (no predecodifica en Python):
#   - Localiza el codestream (J2K crudo FF4F o cajas JP2 hasta jp2c) y
#     recorre la cabecera principal en runtime leyendo SIZ/COD/QCD, validando
#     la geometría estática emitida (ancho, alto, ncomp, bpc=8, un tile,
#     LRCP, 1 capa, sin precintos, transformada 5/3 reversible, 8 bpc,
#     componentes sin submuestreo) y rellenando QEXP/guard del QCD.
#   - Lee SOT y la cabecera de tile hasta SOD (un solo tile y tile-part).
#   - Parsea las cabeceras de paquete (lector de bits MSB con regla 0xFF,
#     tag trees de inclusión e IMSB construidos en runtime, numpasses,
#     código de coma y longitudes) para 1 capa y progresión LRCP.
#   - Decodifica cada codeblock con EBCOT/MQ (19 contextos, tabla QE de 47
#     estados, renorm, bytein con marcador FF) y escribe los coeficientes
#     sesgados (BIAS) en el plano de su componente.
#   - Inversa DWT 5/3 2D en sitio por componente (ocho niveles como máximo),
#     RCT inversa si mct=1 (3 componentes), desplazamiento DC +128, clamp
#     0..255 y salida 8 bpc empaquetada (gris 1 byte/píxel o RGB 3
#     bytes/píxel) en el buffer contiguo `dst`.
#
# Pendiente para lotes posteriores (documentado también en PLAN_BF_JPX):
#   - transformada 9/7 irreversible y cuantización escalar (QCD qntsty 0
#     únicamente en BF; qntsty 1/2 se rechazan con ERR_NO_SOPORTADO),
#   - varios tiles / tile-parts, progresiones RLCP/RPCL/PCRL/CPRL y varias
#     capas,
#   - precintos explícitos (scod bit 0), SOP/EPH (scod bits 1/2),
#   - 16 bits y componentes con submuestreo (xrsiz/yrsiz != 1), signo,
#   - estilos de codeblock BYPASS/LAZY, TERMALL, VSC y HT/HTMIXED
#     (se admiten sty=0 y los bits RESET/SEGSYM),
#   - SYCC/paleta (PCLR/CMAP/CDEF) y ColorSpace ICC.
# Límites prácticos: cap <= 65535, todas las longitudes/índices de la cinta
# por debajo de 2^16 (comparaciones O(1) con desplazamiento de 16 bits),
# `limite_pixeles` acota ancho*alto (por defecto 65536) y `work` aloja las
# matrices sesgadas de los componentes y auxiliares (ver disposicion).

JX_OK = 0
JX_ERR_FORMATO = 1
JX_ERR_NO_SOPORTADO = 2
JX_ERR_PRESUPUESTO = 3
JX_ERR_GEOMETRIA = 4
JX_ERR_TRUNCADO = 5

LIMITE_PIXELES_DEFECTO = 1 << 16
_BIAS_JPX = 2176          # 17 * 128: divisible por 2^7; B-128 = 2048 = 2^11
_C_BIAS = _BIAS_JPX - 128  # 2048
_BE_MAX = 65535


def _jpx_ceildivpow2(a, n):
    if n <= 0:
        return a
    return -((-a) >> n)


def _jpx_tablas_zc():
    lut = [0] * 27
    for hn in range(3):
        for vn in range(3):
            for d in range(3):
                if hn == 0:
                    if vn == 0:
                        n = 0 if d == 0 else (1 if d == 1 else 2)
                    elif vn == 1:
                        n = 3
                    else:
                        n = 4
                elif hn == 1:
                    if vn == 0:
                        n = 5 if d == 0 else 6
                    else:
                        n = 7
                else:
                    n = 8
                lut[(hn * 3 + vn) * 3 + d] = n
    hh = [0] * 12
    for hv in range(3):
        for d in range(4):
            if d == 0:
                n = 0 if hv == 0 else (1 if hv == 1 else 2)
            elif d == 1:
                n = 3 if hv == 0 else (4 if hv == 1 else 5)
            elif d == 2:
                n = 6 if hv == 0 else 7
            else:
                n = 8
            hh[hv * 4 + d] = n
    return lut, hh


def _jpx_tablas_signo():
    ctx = [0] * 9
    xor = [0] * 9
    for hc in (-1, 0, 1):
        for vc in (-1, 0, 1):
            i = (hc + 1) * 3 + (vc + 1)
            if hc == 0 and vc == 0:
                ctx[i], xor[i] = 9, 0
                continue
            x = 0 if (hc > 0 or (hc == 0 and vc > 0)) else 1
            hcn = abs(hc)
            vcn = -vc if hc < 0 else vc
            if hcn == 0:
                c = 10
            elif vcn == -1:
                c = 11
            elif vcn == 0:
                c = 12
            else:
                c = 13
            ctx[i], xor[i] = c, x
    return ctx, xor


_ZC_LUT, _ZC_HH = _jpx_tablas_zc()
_SGN_CTX, _SGN_XOR = _jpx_tablas_signo()


def _calcular_geometria_jpx(ancho, alto, ncomp, nres, cbw_exp, cbh_exp,
                             mct, salida):
    if not (1 <= ancho <= _BE_MAX and 1 <= alto <= _BE_MAX):
        raise ValueError('ancho/alto fuera de rango BF (1..65535)')
    if ancho * alto > _BE_MAX:
        raise ValueError('la imagen excede el límite BF de celdas (65535 px)')
    if ncomp not in (1, 3):
        raise NotImplementedError('JPX BF solo admite ncomp=1 o 3')
    if ncomp == 1:
        mct = 0
    if not (1 <= nres <= 16):
        raise ValueError('nres debe estar entre 1 y 16')
    if not (0 <= cbw_exp <= 16 and 0 <= cbh_exp <= 16):
        raise ValueError('cbw_exp/cbh_exp fuera de rango')
    cbw0 = 1 << cbw_exp
    cbh0 = 1 << cbh_exp
    if cbw0 * cbh0 > 1 << 20:
        raise ValueError('codeblock demasiado grande para BF')
    if salida is None:
        salida = 'rgb' if ncomp == 3 else 'muestras'
    if salida not in ('muestras', 'rgb'):
        raise ValueError("salida debe ser 'muestras' o 'rgb'")
    if ncomp == 1 and salida == 'rgb':
        raise ValueError('salida rgb requiere ncomp=3')
    if ncomp == 3 and salida == 'muestras':
        salida = 'rgb'
    res_w = [_jpx_ceildivpow2(ancho, nres - 1 - r) for r in range(nres)]
    res_h = [_jpx_ceildivpow2(alto, nres - 1 - r) for r in range(nres)]
    bands = []
    cbs = []
    band_idx = 0
    cb_idx = 0
    node_total = 0
    max_nlev = 1
    max_bw = 1
    max_bh = 1
    bp_comp = 1 + 3 * (nres - 1)
    for comp in range(ncomp):
        for r in range(nres):
            if r == 0:
                orients = [0]
            else:
                orients = [1, 2, 3]
            for orient in orients:
                if r == 0:
                    bw, bh = res_w[0], res_h[0]
                    offx, offy = 0, 0
                else:
                    prev_w, prev_h = res_w[r - 1], res_h[r - 1]
                    cur_w, cur_h = res_w[r], res_h[r]
                    hx, hy = cur_w - prev_w, cur_h - prev_h
                    if orient == 1:
                        bw, bh, offx, offy = hx, prev_h, prev_w, 0
                    elif orient == 2:
                        bw, bh, offx, offy = prev_w, hy, 0, prev_h
                    else:
                        bw, bh, offx, offy = hx, hy, prev_w, prev_h
                qidx = 0 if r == 0 else 1 + 3 * (r - 1) + (orient - 1)
                cw = ((bw + cbw0 - 1) // cbw0) if bw > 0 else 0
                ch = ((bh + cbh0 - 1) // cbh0) if bh > 0 else 0
                max_bw = max(max_bw, bw)
                max_bh = max(max_bh, bh)
                levs = []
                if cw > 0 and ch > 0:
                    ww, hh = cw, ch
                    while True:
                        levs.append((ww, hh))
                        if ww == 1 and hh == 1:
                            break
                        ww = (ww + 1) // 2
                        hh = (hh + 1) // 2
                nlev = len(levs)
                max_nlev = max(max_nlev, max(1, nlev))
                offs = []
                acc = 0
                for (ww, hh) in levs:
                    offs.append(acc)
                    acc += ww * hh
                tt_base = node_total
                node_total += acc
                firstcb = cb_idx
                for cy in range(ch):
                    for cx in range(cw):
                        cbx0, cby0 = cx * cbw0, cy * cbh0
                        cww = min(cbw0, bw - cbx0)
                        chh = min(cbh0, bh - cby0)
                        base = (offy + cby0) * ancho + (offx + cbx0)
                        cbs.append({
                            'w': cww, 'h': chh, 'or': orient,
                            'base': base, 'comp': comp, 'band': band_idx,
                        })
                        cb_idx += 1
                bands.append({
                    'comp': comp, 'r': r, 'orient': orient, 'w': bw, 'h': bh,
                    'offx': offx, 'offy': offy, 'cw': cw, 'ch': ch,
                    'qidx': qidx, 'firstcb': firstcb, 'tt_base': tt_base,
                    'nlev': nlev, 'levs': levs, 'offs': offs,
                })
                band_idx += 1
    nb = len(bands)
    ncb = len(cbs)
    packets = []
    for r in range(nres):
        for comp in range(ncomp):
            base = comp * bp_comp + (0 if r == 0 else 1 + 3 * (r - 1))
            packets.append({'base': base, 'nb': 1 if r == 0 else 3})
    maxlev = 1
    while maxlev < max_nlev:
        maxlev <<= 1
    lev_shift = maxlev.bit_length() - 1
    sw_exp = min(cbw_exp, (max_bw - 1).bit_length())
    sh_exp = min(cbh_exp, (max_bh - 1).bit_length())
    stride_shift = sw_exp + 1
    arr_muestras = ((1 << sh_exp) + 2) * (1 << stride_shift)
    total_nodos = max(1, node_total)
    nq = max(1, 1 + 3 * (nres - 1))
    # tablas estaticas TTL indexadas por banda*maxlev+lev
    ttl_off = [0] * (nb * maxlev)
    ttl_w = [0] * (nb * maxlev)
    ttl_h = [0] * (nb * maxlev)
    for b in range(nb):
        bd = bands[b]
        for l, (ww, hh) in enumerate(bd['levs']):
            j = b * maxlev + l
            ttl_off[j] = bd['offs'][l]
            ttl_w[j] = ww
            ttl_h[j] = hh
    arrays = [
        ('QEXP', nq), ('B_NUMBPS', max(1, nb)),
        ('TTI_VAL', total_nodos), ('TTI_LOW', total_nodos),
        ('TTM_VAL', total_nodos), ('TTM_LOW', total_nodos),
        ('CB_NUMBPS', max(1, ncb)), ('CB_NPAS', max(1, ncb)),
        ('CB_LEN', max(1, ncb)), ('CB_START', max(1, ncb)),
        ('CB_INCL', max(1, ncb)), ('CB_PEND', max(1, ncb)),
        ('SIG', arr_muestras), ('NEG', arr_muestras), ('VIS', arr_muestras),
        ('REF', arr_muestras), ('MAG', arr_muestras), ('OFF', arr_muestras),
        ('AUX', max(1, ancho * alto)),
        ('SBUF', max(1, max(ancho, alto))), ('DBUF', max(1, max(ancho, alto))),
        ('MQ_EST', 19), ('MQ_MPS', 19),
        ('PTH_NODE', max(1, maxlev)),
        ('POW2', 17), ('FLOG2', 256),
        ('MQ_QE', 47), ('MQ_NMPS', 47), ('MQ_NLPS', 47), ('MQ_SW', 47),
        ('ZC_LUT', 27), ('ZC_HH', 12),
        ('SGN_CTX', 9), ('SGN_XOR', 9),
        ('B_QIDX', max(1, nb)), ('B_FIRSTCB', max(1, nb)),
        ('B_TT_BASE', max(1, nb)), ('B_TT_NLEV', max(1, nb)),
        ('B_W', max(1, nb)), ('B_H', max(1, nb)),
        ('B_CBW', max(1, nb)), ('B_CBH', max(1, nb)),
        ('TTL_OFF', max(1, nb * maxlev)),
        ('TTL_W', max(1, nb * maxlev)), ('TTL_H', max(1, nb * maxlev)),
        ('PK_BASE', max(1, len(packets))),
        ('PK_NB', max(1, len(packets))),
        ('CB_W', max(1, ncb)), ('CB_H', max(1, ncb)),
        ('CB_OR', max(1, ncb)), ('CB_BASE', max(1, ncb)),
        ('CB_COMP', max(1, ncb)),
    ]
    for c in range(ncomp):
        arrays.append(('PL%d' % c, max(1, ancho * alto)))
    tablas = {
        'POW2': [1 << i for i in range(17)],
        'FLOG2': [(i.bit_length() - 1) if i > 0 else 0 for i in range(256)],
        'MQ_QE': [e[0] for e in MQ_ESTADOS],
        'MQ_NMPS': [e[1] for e in MQ_ESTADOS],
        'MQ_NLPS': [e[2] for e in MQ_ESTADOS],
        'MQ_SW': [e[3] for e in MQ_ESTADOS],
        'ZC_LUT': _ZC_LUT, 'ZC_HH': _ZC_HH,
        'SGN_CTX': _SGN_CTX, 'SGN_XOR': _SGN_XOR,
        'B_QIDX': [b['qidx'] for b in bands] or [0],
        'B_FIRSTCB': [b['firstcb'] for b in bands] or [0],
        'B_TT_BASE': [b['tt_base'] for b in bands] or [0],
        'B_TT_NLEV': [b['nlev'] for b in bands] or [0],
        'B_W': [b['w'] for b in bands] or [0],
        'B_H': [b['h'] for b in bands] or [0],
        'B_CBW': [b['cw'] for b in bands] or [0],
        'B_CBH': [b['ch'] for b in bands] or [0],
        'TTL_OFF': ttl_off or [0], 'TTL_W': ttl_w or [0], 'TTL_H': ttl_h or [0],
        'PK_BASE': [p['base'] for p in packets] or [0],
        'PK_NB': [p['nb'] for p in packets] or [0],
        'CB_W': [c['w'] for c in cbs] or [0],
        'CB_H': [c['h'] for c in cbs] or [0],
        'CB_OR': [c['or'] for c in cbs] or [0],
        'CB_BASE': [c['base'] for c in cbs] or [0],
        'CB_COMP': [c['comp'] for c in cbs] or [0],
    }
    return {
        'ancho': ancho, 'alto': alto, 'ncomp': ncomp, 'nres': nres,
        'cbw_exp': cbw_exp, 'cbh_exp': cbh_exp, 'cbw0': cbw0, 'cbh0': cbh0,
        'mct': int(bool(mct)), 'salida': salida,
        'bands': bands, 'cbs': cbs, 'packets': packets,
        'NB': nb, 'NCB': ncb, 'NPK': len(packets), 'total_nodos': total_nodos,
        'maxlev': maxlev, 'lev_shift': lev_shift,
        'sw_exp': sw_exp, 'sh_exp': sh_exp, 'arr_muestras': arr_muestras,
        'stride_shift': stride_shift, 'nq': nq, 'res_w': res_w, 'res_h': res_h,
        'bytes_salida': ancho * alto * (1 if salida == 'muestras' else 3),
        'arrays': arrays, 'tablas': tablas,
    }


def _escalares_jpx():
    fijos = (['S%d' % i for i in range(10)] +
             ['X%d' % i for i in range(31)] +
             ['CND%d' % i for i in range(3)] +
             ['F%d' % i for i in range(24)] +
             ['L%d' % i for i in range(8)] +
             ['AR_Q', 'AR_R', 'AR_K', 'AR_F', 'AR_L', 'AR_G',
              'AR_1', 'AR_2', 'AR_3', 'AR_4', 'AR_A'])
    pers = [
        'POS', 'BYTE', 'BYTE2', 'VALA', 'VALB', 'VALC', 'VALD', 'LEN',
        'TMP0', 'TMP1', 'TMP2', 'TMP3', 'ERR', 'CS_START', 'CS_END',
        'SOT_POS', 'TDATA_END', 'GUARD', 'STY', 'STY_RESET', 'STY_SEG',
        'MCTCOD', 'BOXPOS', 'LBOX', 'BOXFOUND', 'IDX', 'CNT', 'LIMIT',
        'OFLOW', 'PAYLEN', 'PAYP',
        'PKPOS', 'PKBUF', 'PKCT', 'PKPFF', 'PKLAST', 'PKBIT', 'PKPRES',
        'PKTOTAL', 'PKDPOS', 'PKBAND', 'PKB', 'PKCB', 'PKNB', 'PKBASE', 'PKLEN',
        'PKN', 'PKINC', 'PKNUM', 'PKLENB', 'PKIDX', 'PKR', 'PKDATA',
        'PKNUMB', 'PKX', 'PKY', 'PKCW', 'PKCH', 'PKG',
        'TTUMB', 'TTLOW', 'TTVAL', 'TTL', 'TTX', 'TTY', 'TTWW', 'TTHH',
        'TTNODE', 'TTOFF', 'TTGLOBAL', 'TTFLAG', 'TTZBP', 'TTBAND',
        'TTCX', 'TTCY', 'TTP', 'TTLOOP', 'TTNLEV', 'TTTMP', 'TTVAL2',
        'CBGI', 'CBW', 'CBH', 'CBOR', 'CBBASE', 'CBBAND', 'CBNUMBPS',
        'CBNPAS', 'CBSTART', 'CBLEN', 'CBCOMP', 'GIDX',
        'PASS', 'PLANO', 'TIPO', 'BITV', 'KSTRIPE', 'FILAS', 'XX', 'YY',
        'JJ', 'IDXC', 'VV', 'CTXC', 'XORC', 'SGNV', 'RCV', 'MAGV', 'OFFV',
        'FREEC', 'RLC', 'RLV', 'TEMP0', 'TEMP1', 'TEMP2', 'TEMP3', 'TEMP4',
        'PASSCNT', 'NPASSC', 'STARTB', 'LENB', 'NUMBPSC',
        'MQ_A', 'MQ_CH', 'MQ_CL', 'MQ_CT', 'MQ_BP', 'MQ_START', 'MQ_LEN',
        'MQ_B', 'MQ_B2', 'MQ_ACT', 'MQ_NXT', 'MQ_ESTV', 'MQ_MPSV', 'MQ_QE',
        'MQ_NM', 'MQ_NL', 'MQ_SW', 'MQ_AN', 'MQ_D', 'MQ_TMP', 'MQ_ADD',
        'MQ_LO', 'MQ_HI', 'MQ_CARRY', 'MQ_I', 'MQ_J', 'MQ_K', 'MQ_OLD',
        'DW_R', 'DW_Y', 'DW_X', 'DW_I', 'DW_SN', 'DW_DN', 'DW_N', 'DW_DL',
        'DW_DR', 'DW_SL', 'DW_SR', 'DW_S', 'DW_D', 'DW_T', 'DW_U1', 'DW_U2',
        'DW_ADDR', 'DW_POS', 'DW_J',
        'DW_U3', 'DW_Q', 'DW_REM', 'DW_ROW', 'DW_COL', 'DW_DSTI', 'DW_SRC1',
        'DW_SRC2', 'DW_BASE', 'DW_BASE2', 'DW_CASX', 'DW_CASY', 'DW_PREW',
        'DW_PREH', 'DW_RW', 'DW_RH', 'DW_HX', 'DW_HY', 'DW_SUM',
        'OUTI', 'OUTX', 'OUTY', 'OUTU', 'OUTU1', 'OUTU2', 'OUTU3', 'OUTR',
        'OUTG', 'OUTB', 'OUTBY', 'OUTT', 'OUTQ', 'OUTR2', 'OUTD', 'OUTE',
        'OUTF', 'OUTH', 'IINIT', 'IVAL', 'II', 'IJ', 'IC',
        'WC0', 'WC1', 'WC2', 'WC3', 'WC4', 'WC5', 'WC6', 'WC7',
        'AA0', 'AA1', 'AA2', 'AA3',
        'PKOV', 'PKSAT', 'PKC1', 'PKC2', 'PKC3', 'PKBITS',
        'TTOUT', 'TTCONT', 'TTSAVE', 'TTTMP2', 'TTVAL0', 'TTLOW0',
        'E0', 'E1', 'E2', 'E3', 'E4', 'E5', 'E6', 'E7', 'E8', 'E9',
        'E10', 'E11', 'E12', 'E13', 'E14', 'E15', 'E16', 'E17', 'E18',
        'E19', 'E20', 'E21', 'E22', 'E23', 'E24', 'E25', 'E26', 'E27',
        'E28', 'E29', 'E30', 'E31',
        'PC0', 'PC1', 'PC2', 'PC3', 'PC4', 'PC5', 'PC6', 'PC7',
        'LC0', 'LC1', 'LC2', 'LC3', 'LC4', 'LC5', 'LC6', 'LC7',
    ]
    # los temporales fijos en el centro para acortar saltos
    mitad = len(pers) // 2
    return pers[:mitad] + fijos + pers[mitad:]


def _layout_jpx(work, cap, escalares, arrays):
    C = {'work': work, 'R': work, 'cap': cap, 'B': {}, 'L': {}, 'N': {},
         'COR': {}, 'TMPA': {}, '_BLOQUES': {}}
    start = work + 1 + cap + 16
    C['ESC_LOW'] = start
    cursor = start
    for n in escalares:
        C[n] = cursor
        cursor += 1
    for nombre, tam in arrays:
        tam = max(1, tam)
        block_start = cursor
        cor = block_start + 3
        tmp = cor + 1
        low = cor + 3
        base = cor + tam + 2
        C['COR'][nombre] = cor
        C['TMPA'][nombre] = tmp
        C['L'][nombre] = low
        C['B'][nombre] = base
        C['N'][nombre] = tam
        C['_BLOQUES'][nombre] = (block_start, tam + 6)
        cursor = base + 1
    C['TAM_TRABAJO'] = cursor - work
    return C


def _construir_jpx(ancho, alto, ncomp, nres, cbw_exp, cbh_exp, mct, salida,
                   work, cap):
    if work < 8:
        raise ValueError('work debe ser >= 8 (celdas 0 y 1 de bfasm)')
    if cap < 8 or cap > 60000:
        raise ValueError('cap debe estar entre 8 y 60000')
    geo = _calcular_geometria_jpx(ancho, alto, ncomp, nres, cbw_exp, cbh_exp,
                                  mct, salida)
    if geo['bytes_salida'] > cap:
        raise JpxError('cap=%d no cubre la salida (%d bytes)'
                       % (cap, geo['bytes_salida']))
    escalares = _escalares_jpx()
    C = _layout_jpx(work, cap, escalares, geo['arrays'])
    C.update({
        'ancho': ancho, 'alto': alto, 'ncomp': ncomp, 'nres': nres,
        'ancho_salida': ancho, 'alto_salida': alto,
        'cbw_exp': cbw_exp, 'cbh_exp': cbh_exp, 'cbw0': geo['cbw0'],
        'cbh0': geo['cbh0'], 'mct': geo['mct'], 'salida': geo['salida'],
        'NB': geo['NB'], 'NCB': geo['NCB'], 'NPK': geo['NPK'],
        'total_nodos': geo['total_nodos'], 'maxlev': geo['maxlev'],
        'lev_shift': geo['lev_shift'], 'sw_exp': geo['sw_exp'],
        'sh_exp': geo['sh_exp'], 'arr_muestras': geo['arr_muestras'],
        'stride_shift': geo['stride_shift'],
        'nq': geo['nq'], 'bytes_salida': geo['bytes_salida'],
        '_geo': geo, '_todos_escalares': escalares,
        '_tablas': geo['tablas'],
    })
    return C


def disposicion_jpx_bf(ancho=8, alto=8, *, ncomp=1, nres=1, cbw_exp=6,
                       cbh_exp=6, mct=0, salida=None, work=0, cap=4096):
    """Mapa de celdas BF del decodificador JPX/JPEG2000 emitido.

    Devuelve el diccionario de layout (``B``/``L``/``N`` por matriz, ``COR``,
    ``TMPA``, escalares, ``TAM_TRABAJO``, ``ERR``, ``bytes_salida``,
    ``ancho_salida``/``alto_salida`` y metadatos de geometría).  No emite
    código; sirve para reservar la zona ``work`` antes de llamar a
    ``emitir_jpx_bf``.
    """
    C = _construir_jpx(ancho, alto, ncomp, nres, cbw_exp, cbh_exp, mct,
                       salida, work, cap)
    C.update({
        'ancho_salida': ancho, 'alto_salida': alto,
        'ERR': C['ERR'], 'out_len': None,
        'regiones': {
            'escalares': len(C['_todos_escalares']),
            'tablas': sum(1 for _ in C['_tablas']),
            'muestras': C['arr_muestras'],
            'planos': ncomp * ancho * alto,
        },
    })
    return C


def _comprobar_bf_jpx(b):
    if b.arena is not None or b.mapa is not None or b.solo or b.hueco:
        raise ValueError('jpx.py requiere un BF plano sin arena, sin mapa, '
                         'sin hueco y con solo=False')


class _PoolX:
    def __init__(self, nombres):
        self.libres = list(reversed(nombres))

    def push(self):
        if not self.libres:
            raise RuntimeError('se agotaron las celdas temporales del emisor')
        return self.libres.pop()

    def pop(self, c):
        self.libres.append(c)


class _EmisorX:
    def __init__(self, b, C, src, src_len, dst, out_len):
        self.b = b
        self.C = C
        self.src = src
        self.src_len = src_len
        self.dst = dst
        self.out_len = out_len
        self.F = _PoolX([C['F%d' % i] for i in range(24)])
        self.LP = _PoolX([C['L%d' % i] for i in range(8)])
        self.geo = C['_geo']
        self.W = C['ancho']
        self.H = C['alto']
        self.ncomp = C['ncomp']
        self.nres = C['nres']
        self.mct = C['mct']

    # -- basicos ------------------------------------------------------------
    def poner_local(self, addr, val, tmp):
        b = self.b
        b.clear(addr)
        if val <= 20:
            if val:
                b.add(addr, val)
            return
        digs = str(int(val))
        b.add(addr, int(digs[0]))
        for ch in digs[1:]:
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
                b.add(addr, d)

    def poner(self, addr, val):
        self.poner_local(addr, int(val), self.C['S0'])

    def copiar(self, dst, src):
        if dst == src:
            return
        b = self.b
        b.clear(dst)
        b.clear(self.C['S0'])
        b.copy(src, dst, self.C['S0'])

    def sumar(self, dst, src):
        b = self.b
        if dst == src:
            b.clear(self.C['S4'])
            b.clear(self.C['S0'])
            b.copy(src, self.C['S4'], self.C['S0'])
            b.clear(self.C['S0'])
            b.copy(self.C['S4'], dst, self.C['S0'])
            return
        b.clear(self.C['S0'])
        b.copy(src, dst, self.C['S0'])

    def restar(self, dst, src):
        """dst -= src (mod 2^64); conserva src."""
        b = self.b
        C = self.C
        if dst == src:
            b.clear(dst)
            return
        b.clear(C['S1'])
        b.clear(C['S0'])
        b.copy(src, C['S1'], C['S0'])
        b.while_(C['S1'], lambda: (b.sub(C['S1'], 1), b.sub(dst, 1)))

    def sumar_const(self, dst, n):
        if n == 0:
            return
        if n <= 200:
            self.b.add(dst, n)
            return
        C = self.C
        self.poner(C['S1'], n)
        self.b.while_(C['S1'],
                      lambda: (self.b.sub(C['S1'], 1), self.b.add(dst, 1)))

    def restar_const(self, dst, n):
        if n == 0:
            return
        if n <= 200:
            self.b.sub(dst, n)
            return
        C = self.C
        self.poner(C['S1'], n)
        self.b.while_(C['S1'],
                      lambda: (self.b.sub(C['S1'], 1), self.b.sub(dst, 1)))

    def doble(self, addr):
        C = self.C
        b = self.b
        b.clear(C['S4'])
        b.clear(C['S0'])
        b.copy(addr, C['S4'], C['S0'])
        self.sumar(addr, C['S4'])

    def es_cero(self, a, out):
        C = self.C
        b = self.b
        b.clear(C['S2'])
        b.clear(C['S0'])
        b.copy(a, C['S2'], C['S0'])
        self.poner(out, 1)
        b.if_(C['S2'], lambda: b.clear(out))

    def no_cero(self, a, out):
        C = self.C
        self.es_cero(a, C['S6'])
        self.poner(out, 1)
        self.b.if_(C['S6'], lambda: self.b.clear(out))

    def igual_const(self, a, val, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.restar_const(C['S3'], val)
        self.es_cero(C['S3'], out)
        self.b.clear(C['S3'])

    def igual_celda(self, a, c, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.copiar(C['S4'], c)
        self.restar(C['S3'], C['S4'])
        self.es_cero(C['S3'], out)
        self.b.clear(C['S3'])
        self.b.clear(C['S4'])

    def si(self, cond, body):
        f = self.F.push()
        self.no_cero(cond, f)
        self.b.if_(f, body)
        self.F.pop(f)

    def si_celda(self, cond, body_si, body_no):
        f1 = self.F.push()
        f2 = self.F.push()
        self.no_cero(cond, f1)
        self.es_cero(cond, f2)
        self.b.if_(f1, body_si)
        self.b.if_(f2, body_no)
        self.F.pop(f2)
        self.F.pop(f1)

    def y_logico(self, a, bcell, out):
        C = self.C
        self.poner(out, 1)
        self.es_cero(a, C['S5'])
        self.si(C['S5'], lambda: self.poner(out, 0))
        self.es_cero(bcell, C['S5'])
        self.si(C['S5'], lambda: self.poner(out, 0))

    def repetir(self, n, body):
        ctr = self.LP.push()
        self.poner(ctr, n)
        def paso():
            self.b.sub(ctr, 1)
            body()
        self.b.while_(ctr, paso)
        self.LP.pop(ctr)

    def mientras(self, recomputar, body):
        f = self.F.push()
        recomputar(f)
        def paso():
            body()
            recomputar(f)
        self.b.while_(f, paso)
        self.F.pop(f)

    def while_recomp(self, cond, recomputar, body):
        """while recomputar()->cond != 0: body().  Deja cond a 0."""
        recomputar(cond)
        def paso():
            body()
            recomputar(cond)
        self.b.while_(cond, paso)

    def err_si(self, cond, code):
        self.si(cond, lambda: self.poner(self.C['ERR'], code))

    def si_ok(self, body):
        """Si ERR == 0: body()."""
        f = self.F.push()
        self.es_cero(self.C['ERR'], f)
        self.b.if_(f, body)
        self.F.pop(f)

    def cmp_le(self, a, bcell, out):
        C = self.C
        self.cmp_lt(bcell, a, C['S7'])
        self.es_cero(C['S7'], out)

    def cond_ok(self, f):
        """f = (ERR == 0)."""
        C = self.C
        self.es_cero(C['ERR'], f)

    # -- comparacion rapida (valores < 2^16) --------------------------------
    def cmp_lt(self, a, bcell, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.restar(C['S3'], bcell)
        self.shift_right(C['S3'], 16, C['AR_Q'], C['AR_R'])
        self.no_cero(C['AR_Q'], out)
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        self.b.clear(C['S3'])

    def cmp_ge(self, a, bcell, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.restar(C['S3'], bcell)
        self.shift_right(C['S3'], 16, C['AR_Q'], C['AR_R'])
        self.es_cero(C['AR_Q'], out)
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        self.b.clear(C['S3'])

    def cmp_lt_const(self, a, val, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.restar_const(C['S3'], val)
        self.shift_right(C['S3'], 16, C['AR_Q'], C['AR_R'])
        self.no_cero(C['AR_Q'], out)
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        self.b.clear(C['S3'])

    def cmp_ge_const(self, a, val, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.restar_const(C['S3'], val)
        self.shift_right(C['S3'], 16, C['AR_Q'], C['AR_R'])
        self.es_cero(C['AR_Q'], out)
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        self.b.clear(C['S3'])

    def cmp_eq_const(self, a, val, out):
        self.igual_const(a, val, out)

    # -- aritmetica con intrinsicos de indice.py ----------------------------
    def limpiar_arit(self):
        C = self.C
        for n in ('AR_K', 'AR_F', 'AR_L', 'AR_G', 'AR_1', 'AR_2', 'AR_3',
                  'AR_4', 'AR_A'):
            self.b.clear(C[n])

    def _arit_compacto(self, kind, destinos):
        """Intrínseco aritmético de indice.py con cuerpo lento mínimo.

        Emite las marcas y los 4 valores de 64 bits que bf2c.py reconoce y
        baja a una operación C O(1) (desplazamiento/máscara).  El cuerpo
        entre marcas queda vacío: en un intérprete BF genérico el bloque es
        un no-op, pensado solo para el runtime bf2c (como el resto de
        intrínsecos de la emisión).
        """
        b = self.b
        C = self.C
        anchor = C['AR_A']
        b.clear(anchor)
        b.at(anchor)
        ap = b._fis(anchor)
        vals = [kind] + [b._fis(d) - ap for d in destinos]
        while len(vals) < 4:
            vals.append(0)
        b.emit(indice.MARCA_ARIT_ABRE)
        b.emit(indice._bits_arit(vals))
        b.at(anchor)
        b.emit(indice.MARCA_ARIT_FIN)
        b.pos = ap

    def shift_right(self, val, k, q, rem):
        """q = val >> k; rem = val & ((1<<k)-1).  Conserva val."""
        C = self.C
        k = int(k)
        if k == 0:
            self.copiar(q, val)
            self.b.clear(rem)
            return
        assert 1 <= k <= 16
        self._arit_compacto(10 + k, (val, q, rem))

    def shift_left(self, val, k, out):
        C = self.C
        k = int(k)
        if k == 0:
            self.copiar(out, val)
            return
        assert 1 <= k <= 16
        self._arit_compacto(40 + k, (val, out, 0))

    def extraer_bit(self, val, k, out):
        """out = (val >> k) & 1; k constante 0..15."""
        C = self.C
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        if k > 0:
            self.shift_right(val, k, C['AR_Q'], C['AR_R'])
        else:
            self.copiar(C['AR_Q'], val)
        self.b.clear(C['S3'])
        self.b.clear(C['S4'])
        self.shift_right(C['AR_Q'], 1, C['S3'], C['S4'])
        self.copiar(out, C['S4'])
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        self.b.clear(C['S3'])
        self.b.clear(C['S4'])

    def mul_const(self, dst, src, k):
        C = self.C
        self.poner(dst, 0)
        if k == 0:
            return
        if k == 1:
            self.copiar(dst, src)
            return
        self.copiar(C['X30'], src)
        bits = bin(int(k))[2:][::-1]
        for idx, bit in enumerate(bits):
            if bit == '1':
                self.sumar(dst, C['X30'])
            if idx != len(bits) - 1:
                self.doble(C['X30'])

    # -- acceso a matrices y buffers ----------------------------------------
    def leer_arr(self, nombre, idx, out):
        C = self.C
        indice.leer_idx(self.b, corredor=C['COR'][nombre],
                        base=C['B'][nombre], idx=idx, out=out,
                        tmp=C['TMPA'][nombre])

    def escribir_arr(self, nombre, idx, val):
        C = self.C
        indice.escribir_idx(self.b, corredor=C['COR'][nombre],
                           base=C['B'][nombre], idx=idx, val=val,
                           tmp=C['TMPA'][nombre])

    def leer_buf(self, basebuf, idx, out):
        C = self.C
        R = C['R']
        tmp = C['S6']
        K = basebuf - R - 1
        b = self.b
        b.clear(tmp)
        b.clear(R)
        b.copy(idx, R, tmp)
        b.add(R, 1)
        b.at(R)
        b.emit(indice._lectura_der(K))
        b.clear(out)
        b.copy(R, out, tmp)
        b.clear(R)

    def escribir_buf(self, basebuf, idx, val):
        C = self.C
        R = C['R']
        tmp = C['S6']
        K = basebuf - R - 1
        b = self.b
        b.clear(tmp)
        b.clear(R)
        b.copy(idx, R, tmp)
        b.add(R, 1)
        b.clear(R + 2)
        b.copy(val, R + 2, tmp)
        b.at(R)
        b.emit(indice._escritura_der(K))

    def init_tabla_fisica(self, nombre, valores):
        C = self.C
        tam = C['N'][nombre]
        assert len(valores) == tam, (nombre, len(valores), tam)
        base = C['B'][nombre]
        tmp = C['TEMP0']
        for i in range(tam):
            self.b.clear(tmp)
            self.poner_local(base - i, int(valores[i]), tmp)

    # -- fuentes de bytes ---------------------------------------------------
    def leer_src(self, idx, out):
        """out = src[idx] (sin comprobar limites; idx debe ser valido)."""
        self.leer_buf(self.src, idx, out)

    def leer_src_bounded(self, idx, limite, out, defecto):
        """out = src[idx] si idx < limite; si no, defecto."""
        C = self.C
        self.cmp_lt(idx, limite, C['X0'])
        def si_ok():
            self.leer_src(idx, out)
        def si_no():
            self.poner(out, defecto)
        self.si_celda(C['X0'], si_ok, si_no)

    def leer_u16(self, base_cell, off, out):
        C = self.C
        self.copiar(C['X2'], base_cell)
        if off:
            self.sumar_const(C['X2'], off)
        self.leer_src(C['X2'], C['X3'])
        self.sumar_const(C['X2'], 1)
        self.leer_src(C['X2'], C['X4'])
        self.shift_left(C['X3'], 8, out)
        self.sumar(out, C['X4'])
        self.b.clear(C['X3'])
        self.b.clear(C['X4'])

    def leer_u32_cap(self, base_cell, off, out, oflow):
        """Lee 32 bits big-endian; si > 65535 marca oflow y deja out=65535."""
        C = self.C
        self.poner(out, 0)
        self.poner(oflow, 0)
        self.copiar(C['X2'], base_cell)
        self.sumar_const(C['X2'], off)
        for i in range(4):
            self.leer_src(C['X2'], C['X3'])
            if i < 3:
                self.sumar_const(C['X2'], 1)
            self.shift_left(out, 8, C['X4'])
            self.copiar(out, C['X4'])
            self.sumar(out, C['X3'])
            self.cmp_ge_const(out, 65536, C['X5'])
            def sat(oflow=oflow, out=out):
                self.poner(oflow, 1)
                self.poner(out, 65535)
            self.si(C['X5'], sat)
        self.b.clear(C['X3'])
        self.b.clear(C['X4'])

    def init_estado(self):
        b = self.b
        C = self.C
        for nombre in C.get('_todos_escalares', []):
            b.clear(C[nombre])
        for nombre in C['N']:
            b.clear(C['COR'][nombre])
            b.clear(C['TMPA'][nombre])
        b.clear(self.out_len)

    def init_tablas(self):
        C = self.C
        for nombre, valores in C['_tablas'].items():
            self.init_tabla_fisica(nombre, valores)

    # -- utilidades de control ---------------------------------------------
    def si_falso(self, cond, body):
        f = self.F.push()
        self.es_cero(cond, f)
        self.b.if_(f, body)
        self.F.pop(f)

    def byte_en(self, base, off, out):
        C = self.C
        self.copiar(C['X10'], base)
        if off:
            self.sumar_const(C['X10'], off)
        self.leer_src(C['X10'], out)

    def leer_src_seguro(self, idx, limite, out):
        C = self.C
        self.cmp_lt(idx, limite, C['X14'])
        def ok():
            self.leer_src(idx, out)
        def no():
            self.poner(out, 0)
        self.si_celda(C['X14'], ok, no)

    def leer_src_check(self, idx, limite, out, code=JX_ERR_TRUNCADO):
        C = self.C
        self.cmp_lt(idx, limite, C['X14'])
        def ok():
            self.leer_src(idx, out)
        def no():
            self.poner(out, 0)
            self.poner(C['ERR'], code)
        self.si_celda(C['X14'], ok, no)

    # -- localizacion del codestream (J2K crudo o caja jp2c) ----------------
    def emitir_localizar(self):
        C = self.C
        self.cmp_ge_const(self.src_len, 4, C['WC0'])
        self.si_falso(C['WC0'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
        self.cmp_ge_const(self.src_len, C['cap'] + 1, C['WC0'])
        self.si(C['WC0'], lambda: self.poner(C['ERR'], JX_ERR_PRESUPUESTO))
        self.poner(C['AA0'], 0)
        self.leer_src_seguro(C['AA0'], self.src_len, C['BYTE'])
        self.sumar_const(C['AA0'], 1)
        self.leer_src_seguro(C['AA0'], self.src_len, C['BYTE2'])
        self.igual_const(C['BYTE'], 0xFF, C['AA1'])
        self.igual_const(C['BYTE2'], 0x4F, C['AA2'])
        self.y_logico(C['AA1'], C['AA2'], C['AA3'])

        def crudo():
            self.poner(C['CS_START'], 0)
            self.copiar(C['CS_END'], self.src_len)

        def jp2():
            self.poner(C['WC0'], 1)
            firma = [(4, 0x6A), (5, 0x50), (6, 0x20), (7, 0x20),
                     (8, 0x0D), (9, 0x0A), (10, 0x87), (11, 0x0A)]
            for off, val in firma:
                self.poner(C['AA0'], off)
                self.leer_src_seguro(C['AA0'], self.src_len, C['BYTE'])
                self.igual_const(C['BYTE'], val, C['WC1'])
                self.y_logico(C['WC0'], C['WC1'], C['WC2'])
                self.copiar(C['WC0'], C['WC2'])
            self.si_falso(C['WC0'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
            self.poner(C['BOXPOS'], 0)
            self.poner(C['BOXFOUND'], 0)
            self.while_recomp(C['WC3'], self._cond_box_loop,
                              self._paso_caja)
            self.poner(C['WC0'], 0)
            self.igual_const(C['BOXFOUND'], 0, C['WC1'])
            self.es_cero(C['ERR'], C['WC2'])
            self.y_logico(C['WC1'], C['WC2'], C['WC0'])
            self.si(C['WC0'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))

        self.si_celda(C['AA3'], crudo, jp2)

    def _cond_box_loop(self, out):
        C = self.C
        self.poner(C['WC0'], 1)
        self.es_cero(C['ERR'], C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.es_cero(C['BOXFOUND'], C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.copiar(C['WC5'], C['BOXPOS'])
        self.sumar_const(C['WC5'], 8)
        self.cmp_le(C['WC5'], self.src_len, C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.copiar(out, C['WC0'])

    def _paso_caja(self):
        C = self.C
        self.leer_u32_cap(C['BOXPOS'], 0, C['LBOX'], C['OFLOW'])
        self.si(C['OFLOW'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
        self.poner(C['WC0'], 1)
        for i, val in enumerate((0x6A, 0x70, 0x32, 0x63)):
            self.copiar(C['AA0'], C['BOXPOS'])
            self.sumar_const(C['AA0'], 4 + i)
            self.leer_src_seguro(C['AA0'], self.src_len, C['BYTE'])
            self.igual_const(C['BYTE'], val, C['WC1'])
            self.y_logico(C['WC0'], C['WC1'], C['WC2'])
            self.copiar(C['WC0'], C['WC2'])
        self.copiar(C['WC3'], C['WC0'])
        self.si_celda(C['WC3'], self._caja_jp2c, self._caja_otra)

    def _caja_jp2c(self):
        C = self.C
        self.copiar(C['AA0'], C['BOXPOS'])
        self.sumar_const(C['AA0'], 8)
        self.copiar(C['CS_START'], C['AA0'])
        self.igual_const(C['LBOX'], 0, C['WC4'])
        self.cmp_lt_const(C['LBOX'], 8, C['WC5'])
        # LBOX==0 o LBOX>=8
        def cero():
            self.copiar(C['CS_END'], self.src_len)
            self.poner(C['BOXFOUND'], 1)
        def normal():
            def valido():
                self.copiar(C['CS_END'], C['BOXPOS'])
                self.sumar(C['CS_END'], C['LBOX'])
                self.cmp_le(C['CS_END'], self.src_len, C['WC6'])
                def ok():
                    self.poner(C['BOXFOUND'], 1)
                def mal():
                    self.poner(C['ERR'], JX_ERR_TRUNCADO)
                self.si_celda(C['WC6'], ok, mal)
            def malo():
                self.poner(C['ERR'], JX_ERR_FORMATO)
            self.si_celda(C['WC5'], malo, valido)
        self.si_celda(C['WC4'], cero, normal)

    def _caja_otra(self):
        C = self.C
        self.cmp_lt_const(C['LBOX'], 8, C['WC4'])
        def malo():
            self.poner(C['ERR'], JX_ERR_FORMATO)
        def bueno():
            self.sumar(C['BOXPOS'], C['LBOX'])
        self.si_celda(C['WC4'], malo, bueno)

    # -- marcadores SIZ/COD/QCD ---------------------------------------------
    def _parse_siz(self):
        C = self.C
        self.cmp_ge_const(C['PAYLEN'], 36, C['WC0'])
        def cuerpo():
            self.leer_u16(C['PAYP'], 34, C['VALA'])
            self.igual_const(C['VALA'], self.ncomp, C['WC1'])
            self.si_falso(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_GEOMETRIA))
            self.cmp_ge_const(C['PAYLEN'], 36 + 3 * self.ncomp, C['WC1'])
            self.si_falso(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_TRUNCADO))
            for off, esp in ((2, self.W), (6, self.H), (10, 0), (14, 0)):
                def uno(off=off, esp=esp):
                    self.leer_u32_cap(C['PAYP'], off, C['VALB'], C['OFLOW'])
                    self.si(C['OFLOW'], lambda: self.poner(C['ERR'], JX_ERR_GEOMETRIA))
                    self.igual_const(C['VALB'], esp, C['WC2'])
                    self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_GEOMETRIA))
                self.si_ok(uno)
            for off, minimo in ((18, self.W), (22, self.H)):
                def dos(off=off, minimo=minimo):
                    self.leer_u32_cap(C['PAYP'], off, C['VALB'], C['OFLOW'])
                    self.si(C['OFLOW'], lambda: self.poner(C['ERR'], JX_ERR_GEOMETRIA))
                    self.cmp_ge_const(C['VALB'], minimo, C['WC2'])
                    self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                self.si_ok(dos)
            for off in (26, 30):
                def tres(off=off):
                    self.leer_u32_cap(C['PAYP'], off, C['VALB'], C['OFLOW'])
                    self.si(C['OFLOW'], lambda: self.poner(C['ERR'], JX_ERR_GEOMETRIA))
                    self.igual_const(C['VALB'], 0, C['WC2'])
                    self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                self.si_ok(tres)
            for i in range(self.ncomp):
                base = 36 + 3 * i
                def comp(b=base):
                    self.byte_en(C['PAYP'], b, C['BYTE'])
                    self.igual_const(C['BYTE'], 7, C['WC2'])
                    self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                    self.byte_en(C['PAYP'], b + 1, C['BYTE'])
                    self.igual_const(C['BYTE'], 1, C['WC2'])
                    self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                    self.byte_en(C['PAYP'], b + 2, C['BYTE'])
                    self.igual_const(C['BYTE'], 1, C['WC2'])
                    self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                self.si_ok(comp)
        self.si_celda(C['WC0'], cuerpo,
                      lambda: self.poner(C['ERR'], JX_ERR_FORMATO))

    def _parse_cod(self):
        C = self.C
        self.cmp_ge_const(C['PAYLEN'], 10, C['WC0'])
        def cuerpo():
            def scod():
                self.byte_en(C['PAYP'], 0, C['BYTE'])
                self.shift_right(C['BYTE'], 3, C['AR_Q'], C['AR_R'])
                self.es_cero(C['AR_R'], C['WC2'])
                self.b.clear(C['AR_Q'])
                self.b.clear(C['AR_R'])
                self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
            self.si_ok(scod)
            def prog():
                self.byte_en(C['PAYP'], 1, C['BYTE'])
                self.igual_const(C['BYTE'], 0, C['WC2'])
                self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
            self.si_ok(prog)
            def capas():
                self.leer_u16(C['PAYP'], 2, C['VALB'])
                self.igual_const(C['VALB'], 1, C['WC2'])
                self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
            self.si_ok(capas)
            def mct():
                self.byte_en(C['PAYP'], 4, C['BYTE'])
                self.igual_const(C['BYTE'], self.geo['mct'], C['WC2'])
                self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
            self.si_ok(mct)
            for off, val in ((5, self.nres - 1),
                             (6, self.geo['cbw_exp'] - 2),
                             (7, self.geo['cbh_exp'] - 2),
                             (9, 1)):
                def campo(off=off, val=val):
                    self.byte_en(C['PAYP'], off, C['BYTE'])
                    self.igual_const(C['BYTE'], val, C['WC2'])
                    self.si_falso(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                self.si_ok(campo)
            def sty():
                self.byte_en(C['PAYP'], 8, C['STY'])
                self.poner(C['WC3'], 0)
                for val in (0, 2, 32, 34):
                    self.igual_const(C['STY'], val, C['WC4'])
                    def marca():
                        self.poner(C['WC3'], 1)
                    self.si(C['WC4'], marca)
                self.si_falso(C['WC3'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                self.extraer_bit(C['STY'], 1, C['STY_RESET'])
                self.extraer_bit(C['STY'], 5, C['STY_SEG'])
            self.si_ok(sty)
        self.si_celda(C['WC0'], cuerpo,
                      lambda: self.poner(C['ERR'], JX_ERR_FORMATO))

    def _parse_qcd(self):
        C = self.C
        self.cmp_ge_const(C['PAYLEN'], 1, C['WC0'])
        def cuerpo():
            def guard():
                self.byte_en(C['PAYP'], 0, C['BYTE'])
                self.shift_right(C['BYTE'], 5, C['AR_Q'], C['AR_R'])
                self.copiar(C['GUARD'], C['AR_Q'])
                self.es_cero(C['AR_R'], C['WC1'])
                self.b.clear(C['AR_Q'])
                self.b.clear(C['AR_R'])
                self.si_falso(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
            self.si_ok(guard)
            def exps():
                self.cmp_ge_const(C['PAYLEN'], 1 + self.geo['nq'], C['WC1'])
                def valido():
                    self.poner(C['AA0'], 0)
                    def cuerpo2():
                        self.copiar(C['AA1'], C['PAYP'])
                        self.sumar_const(C['AA1'], 1)
                        self.sumar(C['AA1'], C['AA0'])
                        self.leer_src(C['AA1'], C['BYTE'])
                        self.shift_right(C['BYTE'], 3, C['AR_Q'], C['AR_R'])
                        self.escribir_arr('QEXP', C['AA0'], C['AR_Q'])
                        self.b.clear(C['AR_Q'])
                        self.b.clear(C['AR_R'])
                        self.sumar_const(C['AA0'], 1)
                    self.repetir(self.geo['nq'], cuerpo2)
                def malo():
                    self.poner(C['ERR'], JX_ERR_FORMATO)
                self.si_celda(C['WC1'], valido, malo)
            self.si_ok(exps)
        self.si_celda(C['WC0'], cuerpo,
                      lambda: self.poner(C['ERR'], JX_ERR_FORMATO))

    # -- cabeceras principales, SOT y cabecera de tile ---------------------
    def _cond_marcador(self, out):
        C = self.C
        self.poner(C['WC0'], 1)
        self.es_cero(C['ERR'], C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.igual_const(C['SOT_POS'], 0, C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.copiar(C['WC5'], C['POS'])
        self.sumar_const(C['WC5'], 1)
        self.cmp_lt(C['WC5'], C['CS_END'], C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.copiar(out, C['WC0'])

    def _paso_marcador(self):
        C = self.C
        self.leer_src_seguro(C['POS'], C['CS_END'], C['BYTE'])
        self.igual_const(C['BYTE'], 0xFF, C['WC1'])
        def malo():
            self.poner(C['ERR'], JX_ERR_FORMATO)
        def bueno():
            self.copiar(C['AA0'], C['POS'])
            self.sumar_const(C['AA0'], 1)
            self.leer_src_seguro(C['AA0'], C['CS_END'], C['BYTE2'])
            self.igual_const(C['BYTE2'], 0xFF, C['WC1'])
            def relleno():
                self.sumar_const(C['POS'], 1)
            def real():
                self.igual_const(C['BYTE2'], 0x90, C['WC1'])
                def sot():
                    self.copiar(C['SOT_POS'], C['POS'])
                self.si(C['WC1'], sot)
                self.igual_const(C['BYTE2'], 0xD9, C['WC1'])
                self.si(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
                # marcador con longitud (salvo SOT/EOC)
                self.poner(C['WC2'], 1)
                self.igual_const(C['BYTE2'], 0x90, C['WC1'])
                self.si(C['WC1'], lambda: self.poner(C['WC2'], 0))
                self.igual_const(C['BYTE2'], 0xD9, C['WC1'])
                self.si(C['WC1'], lambda: self.poner(C['WC2'], 0))
                self.si(C['WC2'], self._marcador_con_longitud)
            self.si_celda(C['WC1'], relleno, real)
        self.si_celda(C['WC1'], bueno, malo)

    def _marcador_con_longitud(self):
        C = self.C
        # POS+4 <= CS_END
        self.copiar(C['AA0'], C['POS'])
        self.sumar_const(C['AA0'], 4)
        self.cmp_le(C['AA0'], C['CS_END'], C['WC3'])
        def cab():
            self.leer_u16(C['POS'], 2, C['LEN'])
            self.cmp_ge_const(C['LEN'], 2, C['WC4'])
            self.copiar(C['PAYP'], C['POS'])
            self.sumar_const(C['PAYP'], 4)
            self.copiar(C['AA1'], C['POS'])
            self.sumar_const(C['AA1'], 2)
            self.sumar(C['AA1'], C['LEN'])
            self.cmp_le(C['AA1'], C['CS_END'], C['WC5'])
            self.poner(C['WC6'], 1)
            self.es_cero(C['WC4'], C['WC7'])
            self.si(C['WC7'], lambda: self.poner(C['WC6'], 0))
            self.es_cero(C['WC5'], C['WC7'])
            self.si(C['WC7'], lambda: self.poner(C['WC6'], 0))
            def bueno():
                self.copiar(C['PAYLEN'], C['LEN'])
                self.restar_const(C['PAYLEN'], 2)
                self.igual_const(C['BYTE2'], 0x51, C['WC1'])
                self.si(C['WC1'], self._parse_siz)
                self.igual_const(C['BYTE2'], 0x52, C['WC1'])
                self.si(C['WC1'], self._parse_cod)
                self.igual_const(C['BYTE2'], 0x5C, C['WC1'])
                self.si(C['WC1'], self._parse_qcd)
                for mal in (0x53, 0x5D, 0x5E, 0x5F, 0x60, 0x61):
                    self.igual_const(C['BYTE2'], mal, C['WC1'])
                    self.si(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                self.copiar(C['POS'], C['PAYP'])
                self.sumar(C['POS'], C['PAYLEN'])
            def malo():
                self.poner(C['ERR'], JX_ERR_FORMATO)
            self.si_celda(C['WC6'], bueno, malo)
        def malo2():
            self.poner(C['ERR'], JX_ERR_TRUNCADO)
        self.si_celda(C['WC3'], cab, malo2)

    def emitir_cabeceras(self):
        C = self.C
        self.copiar(C['POS'], C['CS_START'])
        self.sumar_const(C['POS'], 2)
        self.poner(C['SOT_POS'], 0)
        self.while_recomp(C['WC3'], self._cond_marcador,
                          self._paso_marcador)
        # SOT presente?
        self.igual_const(C['SOT_POS'], 0, C['WC0'])
        self.es_cero(C['ERR'], C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.si(C['WC2'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
        self.si_ok(self._parse_sot_y_tile)
        self.si_ok(self._calcular_numbps)

    def _parse_sot_y_tile(self):
        C = self.C
        # SOT_POS + 12 <= CS_END
        self.copiar(C['AA0'], C['SOT_POS'])
        self.sumar_const(C['AA0'], 12)
        self.cmp_le(C['AA0'], C['CS_END'], C['WC0'])
        def val1():
            self.leer_u16(C['SOT_POS'], 2, C['LEN'])
            self.igual_const(C['LEN'], 10, C['WC1'])
            self.si_falso(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
            def isot():
                self.leer_u16(C['SOT_POS'], 4, C['VALA'])
                self.igual_const(C['VALA'], 0, C['WC1'])
                self.si_falso(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
            self.si_ok(isot)
            def psot_c():
                self.leer_u32_cap(C['SOT_POS'], 6, C['VALB'], C['OFLOW'])
                self.si(C['OFLOW'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
                self.byte_en(C['SOT_POS'], 10, C['BYTE'])
                self.igual_const(C['BYTE'], 0, C['WC1'])
                self.si_falso(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                self.byte_en(C['SOT_POS'], 11, C['BYTE'])
                self.cmp_lt_const(C['BYTE'], 2, C['WC1'])
                self.si_falso(C['WC1'], lambda: self.poner(C['ERR'], JX_ERR_NO_SOPORTADO))
                # TDATA_END
                self.igual_const(C['VALB'], 0, C['WC2'])
                def psot0():
                    self.copiar(C['TDATA_END'], C['CS_END'])
                def psotn():
                    self.copiar(C['TDATA_END'], C['SOT_POS'])
                    self.sumar(C['TDATA_END'], C['VALB'])
                    self.cmp_le(C['TDATA_END'], C['CS_END'], C['WC3'])
                    self.si_falso(C['WC3'], lambda: self.poner(C['ERR'], JX_ERR_TRUNCADO))
                self.si_celda(C['WC2'], psot0, psotn)
            self.si_ok(psot_c)
        self.si_celda(C['WC0'], val1,
                      lambda: self.poner(C['ERR'], JX_ERR_TRUNCADO))
        # cabecera de tile hasta SOD
        self.copiar(C['POS'], C['SOT_POS'])
        self.sumar_const(C['POS'], 12)
        self.poner(C['BOXFOUND'], 0)  # reutilizado como "SOD visto"
        self.si_ok(self._bucle_cabecera_tile)
        self.igual_const(C['BOXFOUND'], 0, C['WC0'])
        self.si(C['WC0'], lambda: self.poner(C['ERR'], JX_ERR_FORMATO))
        # POS = inicio de datos del tile; validar POS <= TDATA_END
        self.cmp_le(C['POS'], C['TDATA_END'], C['WC0'])
        self.si_falso(C['WC0'], lambda: self.poner(C['ERR'], JX_ERR_TRUNCADO))

    def _cond_tilehdr(self, out):
        C = self.C
        self.poner(C['WC0'], 1)
        self.es_cero(C['ERR'], C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.igual_const(C['BOXFOUND'], 0, C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.copiar(C['WC5'], C['POS'])
        self.sumar_const(C['WC5'], 1)
        self.cmp_lt(C['WC5'], C['TDATA_END'], C['WC1'])
        self.y_logico(C['WC0'], C['WC1'], C['WC2'])
        self.copiar(C['WC0'], C['WC2'])
        self.copiar(out, C['WC0'])

    def _bucle_cabecera_tile(self):
        C = self.C
        # usar TDATA_END como limite de cabecera (Psot cubre cabecera+datos)
        self.while_recomp(C['WC3'], self._cond_tilehdr, self._paso_tilehdr)

    def _paso_tilehdr(self):
        C = self.C
        self.copiar(C['AA0'], C['POS'])
        self.sumar_const(C['AA0'], 1)
        self.leer_src_seguro(C['AA0'], C['TDATA_END'], C['BYTE2'])
        self.igual_const(C['BYTE2'], 0xFF, C['WC1'])
        self.si(C['WC1'], lambda: self.sumar_const(C['POS'], 1))
        self.si_falso(C['WC1'], self._paso_tilehdr_real)

    def _paso_tilehdr_real(self):
        C = self.C
        self.igual_const(C['BYTE2'], 0x93, C['WC1'])
        def sod():
            self.sumar_const(C['POS'], 2)
            self.poner(C['BOXFOUND'], 1)
        def otro():
            # marcador con longitud en POS+2
            self.copiar(C['AA0'], C['POS'])
            self.sumar_const(C['AA0'], 4)
            self.cmp_le(C['AA0'], C['TDATA_END'], C['WC2'])
            def lee():
                self.leer_u16(C['POS'], 2, C['LEN'])
                self.cmp_ge_const(C['LEN'], 2, C['WC4'])
                self.copiar(C['AA1'], C['POS'])
                self.sumar_const(C['AA1'], 2)
                self.sumar(C['AA1'], C['LEN'])
                self.cmp_le(C['AA1'], C['TDATA_END'], C['WC5'])
                self.poner(C['WC6'], 0)
                self.igual_const(C['BYTE2'], 0x51, C['WC7'])
                self.si(C['WC7'], lambda: self.poner(C['WC6'], 1))
                self.igual_const(C['BYTE2'], 0x52, C['WC7'])
                self.si(C['WC7'], lambda: self.poner(C['WC6'], 1))
                self.igual_const(C['BYTE2'], 0x53, C['WC7'])
                self.si(C['WC7'], lambda: self.poner(C['WC6'], 1))
                self.igual_const(C['BYTE2'], 0x5C, C['WC7'])
                self.si(C['WC7'], lambda: self.poner(C['WC6'], 1))
                self.igual_const(C['BYTE2'], 0x5D, C['WC7'])
                self.si(C['WC7'], lambda: self.poner(C['WC6'], 1))
                self.igual_const(C['BYTE2'], 0x5F, C['WC7'])
                self.si(C['WC7'], lambda: self.poner(C['WC6'], 1))
                self.igual_const(C['BYTE2'], 0x61, C['WC7'])
                self.si(C['WC7'], lambda: self.poner(C['WC6'], 1))
                def valido():
                    self.poner(C['WC3'], 1)
                    self.es_cero(C['WC4'], C['WC7'])
                    self.si(C['WC7'], lambda: self.poner(C['WC3'], 0))
                    self.es_cero(C['WC5'], C['WC7'])
                    self.si(C['WC7'], lambda: self.poner(C['WC3'], 0))
                    def bueno():
                        def es_override():
                            self.poner(C['ERR'], JX_ERR_NO_SOPORTADO)
                        def avanza():
                            self.copiar(C['POS'], C['AA1'])
                        self.si_celda(C['WC6'], es_override, avanza)
                    def malo():
                        self.poner(C['ERR'], JX_ERR_FORMATO)
                    self.si_celda(C['WC3'], bueno, malo)
                self.si_celda(C['WC2'], valido,
                              lambda: self.poner(C['ERR'], JX_ERR_TRUNCADO))
            self.si_celda(C['WC2'], lee,
                          lambda: self.poner(C['ERR'], JX_ERR_TRUNCADO))
        self.si_celda(C['WC1'], sod, otro)

    def _calcular_numbps(self):
        C = self.C
        self.poner(C['AA0'], 0)
        def cuerpo():
            self.leer_arr('B_QIDX', C['AA0'], C['AA1'])
            self.leer_arr('QEXP', C['AA1'], C['AA2'])
            self.copiar(C['AA3'], C['AA2'])
            self.sumar(C['AA3'], C['GUARD'])
            self.poner(C['WC0'], 0)
            self.es_cero(C['AA3'], C['WC1'])
            self.si_falso(C['WC1'], lambda: self.poner(C['WC0'], 1))
            self.si(C['WC0'], lambda: self.restar_const(C['AA3'], 1))
            self.escribir_arr('B_NUMBPS', C['AA0'], C['AA3'])
            self.sumar_const(C['AA0'], 1)
        self.repetir(max(1, self.geo['NB']), cuerpo)

    # -- inicializacion de matrices dinamicas -------------------------------
    def init_dinamico(self):
        C = self.C
        # planos PLc = BIAS
        self.poner(C['IVAL'], _BIAS_JPX)
        for c in range(self.ncomp):
            nombre = 'PL%d' % c
            self.poner(C['IINIT'], 0)
            def cuerpo(nombre=nombre):
                self.escribir_arr(nombre, C['IINIT'], C['IVAL'])
                self.sumar_const(C['IINIT'], 1)
            self.repetir(self.W * self.H, cuerpo)
        # arboles de etiquetas
        total = max(1, self.geo['total_nodos'])
        self.poner(C['IVAL'], 255)
        self.poner(C['IINIT'], 0)
        def init_ti():
            self.escribir_arr('TTI_VAL', C['IINIT'], C['IVAL'])
            self.sumar_const(C['IINIT'], 1)
        self.repetir(total, init_ti)
        self.poner(C['IINIT'], 0)
        def init_tm():
            self.escribir_arr('TTM_VAL', C['IINIT'], C['IVAL'])
            self.sumar_const(C['IINIT'], 1)
        self.repetir(total, init_tm)
        self.poner(C['IINIT'], 0)
        self.poner(C['IVAL'], 0)
        def init_lows():
            self.escribir_arr('TTI_LOW', C['IINIT'], C['IVAL'])
            self.escribir_arr('TTM_LOW', C['IINIT'], C['IVAL'])
            self.sumar_const(C['IINIT'], 1)
        self.repetir(total, init_lows)
        self.poner(C['IINIT'], 0)
        def init_cb():
            self.escribir_arr('CB_INCL', C['IINIT'], C['IVAL'])
            self.escribir_arr('CB_PEND', C['IINIT'], C['IVAL'])
            self.sumar_const(C['IINIT'], 1)
        self.repetir(max(1, self.geo['NCB']), init_cb)

    # -- lector de bits de cabecera de paquete ------------------------------
    def pk_bit(self, out):
        C = self.C
        b = self.b
        # cargar byte si PKCT == 0
        self.es_cero(C['PKCT'], C['PKC1'])
        def carga():
            self.leer_src_check(C['PKPOS'], C['TDATA_END'], C['BYTE'],
                                JX_ERR_TRUNCADO)
            self.sumar_const(C['PKPOS'], 1)
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.shift_right(C['BYTE'], 7, C['AR_Q'], C['AR_R'])
            def con_pff():
                self.copiar(C['PKBUF'], C['AR_R'])
                self.poner(C['PKCT'], 7)
            def sin_pff():
                self.copiar(C['PKBUF'], C['BYTE'])
                self.poner(C['PKCT'], 8)
            self.si_celda(C['PKPFF'], con_pff, sin_pff)
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.igual_const(C['BYTE'], 0xFF, C['TMP3'])
            self.copiar(C['PKPFF'], C['TMP3'])
            self.copiar(C['PKLAST'], C['TMP3'])
        self.si(C['PKC1'], carga)
        # extraer bit: ct--, v = buf >> ct, bit = v & 1
        b.sub(C['PKCT'], 1)
        self.copiar(C['TMP1'], C['PKBUF'])
        self.copiar(C['TMP0'], C['PKCT'])
        def paso_sh():
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.shift_right(C['TMP1'], 1, C['AR_Q'], C['AR_R'])
            self.copiar(C['TMP1'], C['AR_Q'])
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            b.sub(C['TMP0'], 1)
        b.while_(C['TMP0'], paso_sh)
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        self.shift_right(C['TMP1'], 1, C['AR_Q'], C['AR_R'])
        self.copiar(out, C['AR_R'])
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])

    def pk_align(self):
        C = self.C
        self.si(C['PKLAST'], lambda: self.sumar_const(C['PKPOS'], 1))
        for n in ('PKCT', 'PKBUF', 'PKPFF', 'PKLAST'):
            self.b.clear(C[n])

    def pk_bits_const(self, k, out):
        C = self.C
        self.poner(out, 0)
        for _ in range(int(k)):
            self.pk_bit(C['E9'])
            self.doble(out)
            self.sumar(out, C['E9'])

    def pk_bits_cell(self, kcell, out):
        C = self.C
        self.poner(out, 0)
        self.copiar(C['E8'], kcell)
        def paso():
            self.pk_bit(C['E9'])
            self.doble(out)
            self.sumar(out, C['E9'])
            self.cmp_ge_const(out, 65536, C['E7'])
            def sat():
                self.poner(C['ERR'], JX_ERR_FORMATO)
                self.poner(out, 0)
            self.si(C['E7'], sat)
            self.b.sub(C['E8'], 1)
        self.b.while_(C['E8'], paso)

    def _leer_numpasses(self, out):
        C = self.C
        self.pk_bit(C['PKBIT'])
        def uno():
            self.poner(out, 1)
        def mas():
            self.pk_bit(C['E0'])
            def dos():
                self.poner(out, 2)
            def mas2():
                self.pk_bits_const(2, C['E1'])
                self.igual_const(C['E1'], 3, C['E2'])
                def corto():
                    self.copiar(out, C['E1'])
                    self.sumar_const(out, 3)
                def largo():
                    self.pk_bits_const(5, C['E1'])
                    self.igual_const(C['E1'], 31, C['E2'])
                    def medio():
                        self.copiar(out, C['E1'])
                        self.sumar_const(out, 6)
                    def muy_largo():
                        self.pk_bits_const(7, C['E1'])
                        self.copiar(out, C['E1'])
                        self.sumar_const(out, 37)
                    self.si_celda(C['E2'], muy_largo, medio)
                self.si_celda(C['E2'], largo, corto)
            self.si_celda(C['E0'], mas2, dos)
        self.si_celda(C['PKBIT'], mas, uno)

    def _leer_comacode(self, out):
        C = self.C
        self.poner(out, 0)
        self.poner(C['E0'], 1)
        def paso():
            self.pk_bit(C['PKBIT'])
            self.es_cero(C['PKBIT'], C['E1'])
            def cero():
                self.poner(C['E0'], 0)
            def uno():
                self.sumar_const(out, 1)
                self.cmp_ge_const(out, 65, C['E2'])
                def mal():
                    self.poner(C['ERR'], JX_ERR_FORMATO)
                    self.poner(C['E0'], 0)
                self.si(C['E2'], mal)
            self.si_celda(C['E1'], cero, uno)
        self.b.while_(C['E0'], paso)

    # -- tag tree runtime ---------------------------------------------------
    def tt_decode(self, arbol, band_cell, x_cell, y_cell, umbral_cell, out):
        C = self.C
        b = self.b
        # nlev
        self.leer_arr('B_TT_NLEV', band_cell, C['TTNLEV'])
        # construir camino de hoja a raiz: TTL = 0..nlev-1
        self.copiar(C['TTX'], x_cell)
        self.copiar(C['TTY'], y_cell)
        self.poner(C['TTL'], 0)
        def recomp_build(cond):
            self.cmp_lt(C['TTL'], C['TTNLEV'], C['TTCONT'])
            self.copiar(cond, C['TTCONT'])
        def paso_build():
            # idx_level = (band << lev_shift) + TTL
            self.shift_left(band_cell, self.geo['lev_shift'], C['TTTMP'])
            self.sumar(C['TTTMP'], C['TTL'])
            self.leer_arr('TTL_W', C['TTTMP'], C['TTWW'])
            self.leer_arr('TTL_H', C['TTTMP'], C['TTHH'])
            # local = y*w + x
            self._mul_cells(C['TTTMP2'], C['TTY'], C['TTWW'])
            self.sumar(C['TTTMP2'], C['TTX'])
            # global = base[band] + off[idx_level] + local
            self.leer_arr('B_TT_BASE', band_cell, C['TTGLOBAL'])
            self.leer_arr('TTL_OFF', C['TTTMP'], C['TTVAL2'])
            self.sumar(C['TTGLOBAL'], C['TTVAL2'])
            self.sumar(C['TTGLOBAL'], C['TTTMP2'])
            self.escribir_arr('PTH_NODE', C['TTL'], C['TTGLOBAL'])
            # x >>= 1, y >>= 1
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.shift_right(C['TTX'], 1, C['AR_Q'], C['AR_R'])
            self.copiar(C['TTX'], C['AR_Q'])
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.shift_right(C['TTY'], 1, C['AR_Q'], C['AR_R'])
            self.copiar(C['TTY'], C['AR_Q'])
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.sumar_const(C['TTL'], 1)
        self.while_recomp(C['LC0'], recomp_build, paso_build)
        # procesar de raiz (nivel nlev-1) a hoja (nivel 0)
        self.poner(C['TTLOW'], 0)
        self.copiar(C['TTLOOP'], C['TTNLEV'])
        def paso_nivel():
            b.sub(C['TTLOOP'], 1)
            self.leer_arr('PTH_NODE', C['TTLOOP'], C['TTNODE'])
            self.leer_arr(arbol + '_LOW', C['TTNODE'], C['TTLOW0'])
            self.leer_arr(arbol + '_VAL', C['TTNODE'], C['TTVAL'])
            # if low > low_node: low_node = low else low = low_node
            self.cmp_lt(C['TTLOW0'], C['TTLOW'], C['TTCONT'])
            self.si(C['TTCONT'], lambda: self.copiar(C['TTLOW0'], C['TTLOW']))
            self.si_falso(C['TTCONT'], lambda: self.copiar(C['TTLOW'], C['TTLOW0']))
            def recomp_while(cond):
                self.cmp_lt(C['TTLOW'], umbral_cell, C['E0'])
                self.cmp_lt(C['TTLOW'], C['TTVAL'], C['E1'])
                self.y_logico(C['E0'], C['E1'], C['E2'])
                self.copiar(cond, C['E2'])
            def paso_while():
                self.pk_bit(C['PKBIT'])
                self.es_cero(C['PKBIT'], C['E3'])
                def bit0():
                    self.sumar_const(C['TTLOW'], 1)
                def bit1():
                    self.copiar(C['TTVAL'], C['TTLOW'])
                    self.escribir_arr(arbol + '_VAL', C['TTNODE'], C['TTLOW'])
                self.si_celda(C['E3'], bit0, bit1)
            self.while_recomp(C['LC1'], recomp_while, paso_while)
            self.escribir_arr(arbol + '_LOW', C['TTNODE'], C['TTLOW'])
        b.while_(C['TTLOOP'], paso_nivel)
        # salida: VAL[hoja] < umbral (PTH_NODE[0])
        self.poner(C['TTTMP'], 0)
        self.leer_arr('PTH_NODE', C['TTTMP'], C['TTNODE'])
        self.leer_arr(arbol + '_VAL', C['TTNODE'], C['TTVAL'])
        self.cmp_lt(C['TTVAL'], umbral_cell, out)

    def _mul_cells(self, dst, a, bcell):
        """dst = a * bcell (conserva ambos); usa AA3 como contador."""
        C = self.C
        self.poner(dst, 0)
        self.copiar(C['AA3'], bcell)
        def paso():
            self.sumar(dst, a)
            self.b.sub(C['AA3'], 1)
        self.b.while_(C['AA3'], paso)

    # -- paquetes (1 capa, LRCP, sin precintos) ------------------------------
    def _cond_lt_ok(self, a, bcell, out):
        C = self.C
        self.cmp_lt(a, bcell, out)
        self.es_cero(C['ERR'], C['PC6'])
        self.y_logico(out, C['PC6'], C['PC5'])
        self.copiar(out, C['PC5'])

    def _cond_lt_const_ok(self, a, val, out):
        C = self.C
        self.cmp_lt_const(a, val, out)
        self.es_cero(C['ERR'], C['PC6'])
        self.y_logico(out, C['PC6'], C['PC5'])
        self.copiar(out, C['PC5'])

    def emitir_paquetes(self):
        C = self.C
        self.copiar(C['PKPOS'], C['POS'])
        self.poner(C['CNT'], 0)
        self.while_recomp(C['PC0'],
                          lambda c: self._cond_lt_const_ok(C['CNT'],
                                                           self.geo['NPK'],
                                                           C['PC0']),
                          self._paso_paquete_global)

    def _paso_paquete_global(self):
        C = self.C
        self.si_ok(self._paquete_uno)
        self.sumar_const(C['CNT'], 1)

    def _paquete_uno(self):
        C = self.C
        for n in ('PKBUF', 'PKCT', 'PKPFF', 'PKLAST'):
            self.b.clear(C[n])
        self.pk_bit(C['PKPRES'])
        self.si(C['PKPRES'], self._paquete_presente)
        self.si_falso(C['PKPRES'], self.pk_align)

    def _paquete_presente(self):
        C = self.C
        self.leer_arr('PK_BASE', C['CNT'], C['PKBASE'])
        self.leer_arr('PK_NB', C['CNT'], C['PKNB'])
        self.poner(C['PKBAND'], 0)
        self.poner(C['PKTOTAL'], 0)
        # 1) cabeceras de codeblocks por banda
        self.while_recomp(C['PC1'],
                          lambda c: self._cond_lt_ok(C['PKBAND'],
                                                      C['PKNB'], C['PC1']),
                          self._hdr_banda)
        # 2) alinear y asignar inicios de datos
        self.pk_align()
        self.copiar(C['PKDPOS'], C['PKPOS'])
        self.poner(C['PKBAND'], 0)
        self.si_ok(self._asignar_datos)
        # avanzar POS de paquete
        self.copiar(C['PKPOS'], C['PKDPOS'])
        self.cmp_le(C['PKPOS'], C['TDATA_END'], C['PC3'])
        def mal():
            self.poner(C['ERR'], JX_ERR_TRUNCADO)
        def bueno():
            pass
        self.si_ok(lambda: self.si_falso(C['PC3'], mal))

    def _hdr_banda(self):
        C = self.C
        self.copiar(C['PKB'], C['PKBASE'])
        self.sumar(C['PKB'], C['PKBAND'])
        self.leer_arr('B_CBW', C['PKB'], C['PKCW'])
        self.leer_arr('B_CBH', C['PKB'], C['PKCH'])
        self.leer_arr('B_FIRSTCB', C['PKB'], C['PKCB'])
        self.leer_arr('B_NUMBPS', C['PKB'], C['PKNUMB'])
        self.poner(C['PKY'], 0)
        self.while_recomp(C['PC2'],
                          lambda c: self._cond_lt_ok(C['PKY'],
                                                      C['PKCH'], C['PC2']),
                          self._hdr_fila_cb)
        self.sumar_const(C['PKBAND'], 1)

    def _hdr_fila_cb(self):
        C = self.C
        self._mul_cells(C['PKG'], C['PKY'], C['PKCW'])
        self.poner(C['PKX'], 0)
        self.while_recomp(C['PC3'],
                          lambda c: self._cond_lt_ok(C['PKX'],
                                                      C['PKCW'], C['PC3']),
                          self._hdr_cb_uno)
        self.sumar_const(C['PKY'], 1)

    def _hdr_cb_uno(self):
        C = self.C
        self.copiar(C['PKIDX'], C['PKG'])
        self.sumar(C['PKIDX'], C['PKX'])
        self.sumar(C['PKIDX'], C['PKCB'])
        self.poner(C['PKC3'], 1)
        self.tt_decode('TTI', C['PKB'], C['PKX'], C['PKY'], C['PKC3'],
                       C['PKC2'])
        self.si(C['PKC2'], self._cb_incluido)
        self.sumar_const(C['PKX'], 1)

    def _cb_incluido(self):
        C = self.C
        # IMSB: i=0; mientras no TT decode(umbral=i): i++
        self.poner(C['TTZBP'], 0)
        self.poner(C['PC4'], 1)
        def paso():
            self.tt_decode('TTM', C['PKB'], C['PKX'], C['PKY'],
                           C['TTZBP'], C['PKC2'])
            self.es_cero(C['PKC2'], C['PC6'])
            def falso():
                self.sumar_const(C['TTZBP'], 1)
                self.cmp_ge_const(C['TTZBP'], 65, C['PC7'])
                def mal():
                    self.poner(C['ERR'], JX_ERR_FORMATO)
                    self.poner(C['PC4'], 0)
                self.si(C['PC7'], mal)
            def cierto():
                self.poner(C['PC4'], 0)
            self.si_celda(C['PC6'], falso, cierto)
        self.b.while_(C['PC4'], paso)
        # cb numbps = band_numbps - zbp + 1, clamp 0..16
        self.copiar(C['E0'], C['PKNUMB'])
        self.sumar_const(C['E0'], 1)
        self.cmp_ge(C['E0'], C['TTZBP'], C['E1'])
        def valido():
            self.copiar(C['E2'], C['PKNUMB'])
            self.restar(C['E2'], C['TTZBP'])
            self.sumar_const(C['E2'], 1)
        def nulo():
            self.poner(C['E2'], 0)
        self.si_celda(C['E1'], valido, nulo)
        self.cmp_ge_const(C['E2'], 17, C['E3'])
        def grande():
            self.poner(C['ERR'], JX_ERR_NO_SOPORTADO)
            self.poner(C['E2'], 0)
        self.si(C['E3'], grande)
        self.escribir_arr('CB_NUMBPS', C['PKIDX'], C['E2'])
        # numpasses
        self._leer_numpasses(C['PKNUM'])
        self.cmp_ge_const(C['PKNUM'], 110, C['E3'])
        def np_mal():
            self.poner(C['ERR'], JX_ERR_NO_SOPORTADO)
        self.si(C['E3'], np_mal)
        # comacode
        self._leer_comacode(C['PKINC'])
        self.copiar(C['PKLENB'], C['PKINC'])
        self.sumar_const(C['PKLENB'], 3)
        # nbits = numlenbits + FLOG2[numpasses]
        self.leer_arr('FLOG2', C['PKNUM'], C['E4'])
        self.copiar(C['E5'], C['PKLENB'])
        self.sumar(C['E5'], C['E4'])
        self.cmp_ge_const(C['E5'], 33, C['E6'])
        def nb_mal():
            self.poner(C['ERR'], JX_ERR_NO_SOPORTADO)
        self.si(C['E6'], nb_mal)
        self.pk_bits_cell(C['E5'], C['PKLEN'])
        # acumular
        self.escribir_arr('CB_NPAS', C['PKIDX'], C['PKNUM'])
        self.escribir_arr('CB_LEN', C['PKIDX'], C['PKLEN'])
        self.poner(C['E7'], 1)
        self.escribir_arr('CB_INCL', C['PKIDX'], C['E7'])
        self.escribir_arr('CB_PEND', C['PKIDX'], C['E7'])
        self.sumar(C['PKTOTAL'], C['PKLEN'])
        self.cmp_ge_const(C['PKTOTAL'], 65536, C['E8'])
        def tot_mal():
            self.poner(C['ERR'], JX_ERR_FORMATO)
        self.si(C['E8'], tot_mal)

    def _asignar_datos(self):
        C = self.C
        self.while_recomp(C['PC1'],
                          lambda c: self._cond_lt_ok(C['PKBAND'],
                                                      C['PKNB'], C['PC1']),
                          self._datos_banda)
        self.poner(C['PKBAND'], 0)

    def _datos_banda(self):
        C = self.C
        self.copiar(C['PKB'], C['PKBASE'])
        self.sumar(C['PKB'], C['PKBAND'])
        self.leer_arr('B_CBW', C['PKB'], C['PKCW'])
        self.leer_arr('B_CBH', C['PKB'], C['PKCH'])
        self.leer_arr('B_FIRSTCB', C['PKB'], C['PKCB'])
        self.poner(C['PKY'], 0)
        self.while_recomp(C['PC2'],
                          lambda c: self._cond_lt_ok(C['PKY'],
                                                      C['PKCH'], C['PC2']),
                          self._datos_fila)
        self.sumar_const(C['PKBAND'], 1)

    def _datos_fila(self):
        C = self.C
        self._mul_cells(C['PKG'], C['PKY'], C['PKCW'])
        self.poner(C['PKX'], 0)
        self.while_recomp(C['PC3'],
                          lambda c: self._cond_lt_ok(C['PKX'],
                                                      C['PKCW'], C['PC3']),
                          self._datos_cb)
        self.sumar_const(C['PKY'], 1)

    def _datos_cb(self):
        C = self.C
        self.copiar(C['PKIDX'], C['PKG'])
        self.sumar(C['PKIDX'], C['PKX'])
        self.sumar(C['PKIDX'], C['PKCB'])
        self.leer_arr('CB_INCL', C['PKIDX'], C['E0'])
        def incl():
            self.leer_arr('CB_PEND', C['PKIDX'], C['E1'])
            def pend():
                self.escribir_arr('CB_START', C['PKIDX'], C['PKDPOS'])
                self.leer_arr('CB_LEN', C['PKIDX'], C['E2'])
                self.sumar(C['PKDPOS'], C['E2'])
                self.poner(C['E3'], 0)
                self.escribir_arr('CB_PEND', C['PKIDX'], C['E3'])
            self.si(C['E1'], pend)
        self.si(C['E0'], incl)
        self.sumar_const(C['PKX'], 1)

    # -- MQ decoder runtime -------------------------------------------------
    def shr(self, val, k, q, rem):
        self.b.clear(q)
        self.b.clear(rem)
        self.shift_right(val, k, q, rem)

    def shl(self, val, k, out):
        self.shift_left(val, k, out)

    def _mq_byte_at(self, idx, out):
        C = self.C
        self.cmp_lt(idx, C['MQ_LEN'], C['MQ_TMP'])
        def ok():
            self.copiar(C['MQ_OLD'], C['MQ_START'])
            self.sumar(C['MQ_OLD'], idx)
            self.leer_src(C['MQ_OLD'], out)
        def no():
            self.poner(out, 0xFF)
        self.si_celda(C['MQ_TMP'], ok, no)

    def _mq_add_c(self, hi_cell, lo_cell):
        C = self.C
        b = self.b
        # suma = CL + lo -> carry + nuevo CL
        self.copiar(C['MQ_ADD'], C['MQ_CL'])
        self.sumar(C['MQ_ADD'], lo_cell)
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        self.shift_right(C['MQ_ADD'], 16, C['AR_Q'], C['AR_R'])
        self.copiar(C['MQ_CL'], C['AR_R'])
        self.copiar(C['MQ_CARRY'], C['AR_Q'])
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        # CH = (CH + hi + carry) & 0xffff
        self.sumar(C['MQ_CH'], hi_cell)
        self.sumar(C['MQ_CH'], C['MQ_CARRY'])
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        self.shift_right(C['MQ_CH'], 16, C['AR_Q'], C['AR_R'])
        self.copiar(C['MQ_CH'], C['AR_R'])
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])

    def _mq_cshl(self, k):
        C = self.C
        b = self.b
        # newCH_low = CL >> (16-k)
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        self.shift_right(C['MQ_CL'], 16 - k, C['AR_Q'], C['AR_R'])
        self.copiar(C['MQ_LO'], C['AR_Q'])
        # CH << k & 0xffff
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        self.shift_left(C['MQ_CH'], k, C['MQ_ADD'])
        self.shift_right(C['MQ_ADD'], 16, C['AR_Q'], C['AR_R'])
        self.copiar(C['MQ_HI'], C['AR_R'])
        self.sumar(C['MQ_HI'], C['MQ_LO'])
        # CL << k & 0xffff
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        self.shift_left(C['MQ_CL'], k, C['MQ_ADD'])
        self.shift_right(C['MQ_ADD'], 16, C['AR_Q'], C['AR_R'])
        self.copiar(C['MQ_LO'], C['AR_R'])
        self.copiar(C['MQ_CH'], C['MQ_HI'])
        self.copiar(C['MQ_CL'], C['MQ_LO'])
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])

    def _mq_bytein(self):
        C = self.C
        b = self.b
        self._mq_byte_at(C['MQ_BP'], C['MQ_ACT'])
        self.copiar(C['MQ_ADD'], C['MQ_BP'])
        self.sumar_const(C['MQ_ADD'], 1)
        self._mq_byte_at(C['MQ_ADD'], C['MQ_NXT'])
        self.igual_const(C['MQ_ACT'], 0xFF, C['MQ_TMP'])
        def no_ff():
            self.sumar_const(C['MQ_BP'], 1)
            self.shift_left(C['MQ_NXT'], 8, C['MQ_LO'])
            self.poner(C['MQ_HI'], 0)
            self._mq_add_c(C['MQ_HI'], C['MQ_LO'])
            self.poner(C['MQ_CT'], 8)
        def es_ff():
            self.cmp_ge_const(C['MQ_NXT'], 0x90, C['MQ_TMP'])
            def marcador():
                self.poner(C['MQ_HI'], 0)
                self.poner(C['MQ_LO'], 0xFF00)
                self._mq_add_c(C['MQ_HI'], C['MQ_LO'])
                self.poner(C['MQ_CT'], 8)
            def normal_ff():
                self.sumar_const(C['MQ_BP'], 1)
                self.shift_left(C['MQ_NXT'], 9, C['MQ_ADD'])
                b.clear(C['AR_Q'])
                b.clear(C['AR_R'])
                self.shift_right(C['MQ_ADD'], 16, C['AR_Q'], C['AR_R'])
                self.copiar(C['MQ_HI'], C['AR_Q'])
                self.copiar(C['MQ_LO'], C['AR_R'])
                b.clear(C['AR_Q'])
                b.clear(C['AR_R'])
                self._mq_add_c(C['MQ_HI'], C['MQ_LO'])
                self.poner(C['MQ_CT'], 7)
            self.si_celda(C['MQ_TMP'], marcador, normal_ff)
        self.si_celda(C['MQ_TMP'], es_ff, no_ff)

    def _mq_renorm(self):
        C = self.C
        def recomp(cond):
            self.cmp_lt_const(C['MQ_A'], 0x8000, cond)
        def paso():
            self.es_cero(C['MQ_CT'], C['MQ_TMP'])
            self.si(C['MQ_TMP'], self._mq_bytein)
            self.doble(C['MQ_A'])
            self._mq_cshl(1)
            self.restar_const(C['MQ_CT'], 1)
        self.while_recomp(C['MQ_K'], recomp, paso)

    def _mq_flip_mps(self):
        C = self.C
        self.es_cero(C['MQ_MPSV'], C['MQ_MPSV'])

    def _mq_guardar(self, cx_cell):
        C = self.C
        self.escribir_arr('MQ_EST', cx_cell, C['MQ_ESTV'])
        self.escribir_arr('MQ_MPS', cx_cell, C['MQ_MPSV'])

    def mq_dec(self, cx_cell, out_cell):
        C = self.C
        b = self.b
        self.leer_arr('MQ_EST', cx_cell, C['MQ_ESTV'])
        self.leer_arr('MQ_MPS', cx_cell, C['MQ_MPSV'])
        self.leer_arr('MQ_QE', C['MQ_ESTV'], C['MQ_QE'])
        self.leer_arr('MQ_NMPS', C['MQ_ESTV'], C['MQ_NM'])
        self.leer_arr('MQ_NLPS', C['MQ_ESTV'], C['MQ_NL'])
        self.leer_arr('MQ_SW', C['MQ_ESTV'], C['MQ_SW'])
        self.copiar(C['MQ_AN'], C['MQ_A'])
        self.restar(C['MQ_AN'], C['MQ_QE'])
        # f1 = CH < QE ; f2 = AN < QE ; f3 = AN < 0x8000
        self.cmp_lt(C['MQ_CH'], C['MQ_QE'], C['MQ_B'])
        self.cmp_lt(C['MQ_AN'], C['MQ_QE'], C['MQ_B2'])
        self.cmp_lt_const(C['MQ_AN'], 0x8000, C['MQ_TMP'])
        # si c >= qe: CH -= qe
        def resta_ch():
            self.restar(C['MQ_CH'], C['MQ_QE'])
        self.si_falso(C['MQ_B'], resta_ch)
        # mps_out = (f1 == f2) = not ((f1+f2)&1)
        self.copiar(C['MQ_I'], C['MQ_B'])
        self.sumar(C['MQ_I'], C['MQ_B2'])
        self.shr(C['MQ_I'], 1, C['AR_Q'], C['AR_R'])
        self.es_cero(C['AR_R'], C['MQ_I'])
        b.clear(C['AR_Q'])
        b.clear(C['AR_R'])
        # A_nueva = QE si f1 (c<qe) si no AN (a=A-QE)
        self.copiar(C['MQ_A'], C['MQ_AN'])
        def a_qe():
            self.copiar(C['MQ_A'], C['MQ_QE'])
        self.si(C['MQ_B'], a_qe)
        # renorm_flag = f1 | f3
        self.copiar(C['MQ_ACT'], C['MQ_B'])
        self.sumar(C['MQ_ACT'], C['MQ_TMP'])
        self.no_cero(C['MQ_ACT'], C['MQ_J'])
        def renorm_si():
            self.copiar(C['MQ_ESTV'], C['MQ_NL'])
            self.poner(C['MQ_D'], 1)
            self.restar(C['MQ_D'], C['MQ_MPSV'])
            def caso_mps():
                self.copiar(C['MQ_ESTV'], C['MQ_NM'])
                self.copiar(C['MQ_D'], C['MQ_MPSV'])
            def caso_lps():
                self.si(C['MQ_SW'], self._mq_flip_mps)
            self.si_celda(C['MQ_I'], caso_mps, caso_lps)
            self._mq_guardar(cx_cell)
            self._mq_renorm()
        def sin_renorm():
            self.copiar(C['MQ_D'], C['MQ_MPSV'])
        self.si_celda(C['MQ_J'], renorm_si, sin_renorm)
        self.copiar(out_cell, C['MQ_D'])

    def mq_reiniciar_contextos(self):
        C = self.C
        self.poner(C['MQ_I'], 0)
        self.poner(C['E0'], 0)
        def paso():
            self.escribir_arr('MQ_EST', C['MQ_I'], C['E0'])
            self.escribir_arr('MQ_MPS', C['MQ_I'], C['E0'])
            self.sumar_const(C['MQ_I'], 1)
        def recomp(cond):
            self.cmp_lt_const(C['MQ_I'], 19, cond)
        self.while_recomp(C['MQ_J'], recomp, paso)
        # indices 0, 17, 18 (usamos una celda temporal para el indice)
        for idx, val in ((0, 4), (17, 3), (18, 46)):
            self.poner(C['E1'], idx)
            self.poner(C['E0'], val)
            self.escribir_arr('MQ_EST', C['E1'], C['E0'])

    def _const_zero(self):
        C = self.C
        self.poner(C['E0'], 0)
        return C['E0']

    def mq_init_codeblock(self):
        C = self.C
        self.copiar(C['MQ_START'], C['CBSTART'])
        self.copiar(C['MQ_LEN'], C['CBLEN'])
        self.poner(C['MQ_BP'], 0)
        self.poner(C['MQ_A'], 0x8000)
        self.poner(C['MQ_CT'], 0)
        self.mq_reiniciar_contextos()
        self.poner(C['E0'], 0)
        self._mq_byte_at(C['E0'], C['MQ_CH'])
        self.poner(C['MQ_CL'], 0)
        self._mq_bytein()
        self._mq_cshl(7)
        self.restar_const(C['MQ_CT'], 7)

    # -- EBCOT: contextos ---------------------------------------------------
    def _cargar_vecinos_sig(self):
        """E0..E7 = SIG de W,E,N,S,NW,NE,SW,SE alrededor de IDXC."""
        C = self.C
        sp = 1 << (self.C['sw_exp'] + 1)
        offs = (-1, 1, -sp, sp, -sp - 1, -sp + 1, sp - 1, sp + 1)
        for i, off in enumerate(offs):
            self.copiar(C['TEMP0'], C['IDXC'])
            if off < 0:
                self.restar_const(C['TEMP0'], -off)
            elif off > 0:
                self.sumar_const(C['TEMP0'], off)
            self.leer_arr('SIG', C['TEMP0'], C['E%d' % i])

    def _tiene_vecino_sig(self, out):
        C = self.C
        self._cargar_vecinos_sig()
        self.poner(C['TEMP1'], 0)
        for i in range(8):
            self.sumar(C['TEMP1'], C['E%d' % i])
        self.no_cero(C['TEMP1'], out)

    def _ctx_zc(self, out):
        C = self.C
        self._cargar_vecinos_sig()
        # hn = W+E = E0+E1 ; vn = N+S = E2+E3 ; d = diagonales
        self.copiar(C['TEMP1'], C['E0'])
        self.sumar(C['TEMP1'], C['E1'])
        self.copiar(C['TEMP2'], C['E2'])
        self.sumar(C['TEMP2'], C['E3'])
        self.poner(C['TEMP3'], 0)
        for i in (4, 5, 6, 7):
            self.sumar(C['TEMP3'], C['E%d' % i])
        # orient == 1: intercambia hn/vn
        self.igual_const(C['CBOR'], 1, C['E8'])
        def swap():
            self.copiar(C['E9'], C['TEMP1'])
            self.copiar(C['TEMP1'], C['TEMP2'])
            self.copiar(C['TEMP2'], C['E9'])
        self.si(C['E8'], swap)
        self.igual_const(C['CBOR'], 3, C['E8'])
        def hh():
            # hv = min(hn+vn,2); dcat = min(d,3)
            self.copiar(C['E9'], C['TEMP1'])
            self.sumar(C['E9'], C['TEMP2'])
            self.cmp_ge_const(C['E9'], 2, C['E10'])
            def cap1():
                self.poner(C['E9'], 2)
            self.si(C['E10'], cap1)
            self.cmp_ge_const(C['TEMP3'], 3, C['E10'])
            def cap2():
                self.poner(C['TEMP3'], 3)
            self.si(C['E10'], cap2)
            # idx = hv*4 + d
            self.copiar(C['E11'], C['E9'])
            for _ in range(2):
                self.doble(C['E11'])
            self.sumar(C['E11'], C['TEMP3'])
            self.leer_arr('ZC_HH', C['E11'], out)
        def no_hh():
            self.cmp_ge_const(C['TEMP3'], 2, C['E10'])
            def cap():
                self.poner(C['TEMP3'], 2)
            self.si(C['E10'], cap)
            # idx = (hn*3+vn)*3 + d
            self.mul_const(C['E11'], C['TEMP1'], 3)
            self.sumar(C['E11'], C['TEMP2'])
            self.mul_const(C['E12'], C['E11'], 3)
            self.copiar(C['E11'], C['E12'])
            self.sumar(C['E11'], C['TEMP3'])
            self.leer_arr('ZC_LUT', C['E11'], out)
        self.si_celda(C['E8'], hh, no_hh)

    def _ctx_signo(self, out_ctx, out_xor):
        C = self.C
        sp = 1 << (C['sw_exp'] + 1)
        # W=idx-1, E=idx+1, N=idx-sp, S=idx+sp
        offs = (-1, 1, -sp, sp)
        # E0..E3 = positivos (sig - neg); E4..E7 = negativos (neg)
        for i, off in enumerate(offs):
            self.copiar(C['TEMP0'], C['IDXC'])
            if off < 0:
                self.restar_const(C['TEMP0'], -off)
            else:
                self.sumar_const(C['TEMP0'], off)
            self.leer_arr('SIG', C['TEMP0'], C['E%d' % i])
            self.leer_arr('NEG', C['TEMP0'], C['E%d' % (i + 4)])
            self.restar(C['E%d' % i], C['E%d' % (i + 4)])
        # horizontal: a = pe+pw = E1+E0 ; b = ne+nw = E5+E4
        self.copiar(C['E8'], C['E1'])
        self.sumar(C['E8'], C['E0'])
        self.no_cero(C['E8'], C['E9'])  # apos
        self.copiar(C['E10'], C['E5'])
        self.sumar(C['E10'], C['E4'])
        self.no_cero(C['E10'], C['E11'])  # bneg
        self.poner(C['E12'], 1)
        self.sumar(C['E12'], C['E9'])
        self.restar(C['E12'], C['E11'])  # hc1 = hc+1 (0..2)
        # vertical: c = pn+ps = E2+E3 ; d = nn+ns = E6+E7
        self.copiar(C['E8'], C['E2'])
        self.sumar(C['E8'], C['E3'])
        self.no_cero(C['E8'], C['E9'])
        self.copiar(C['E10'], C['E6'])
        self.sumar(C['E10'], C['E7'])
        self.no_cero(C['E10'], C['E11'])
        self.poner(C['E13'], 1)
        self.sumar(C['E13'], C['E9'])
        self.restar(C['E13'], C['E11'])  # vc1
        # idx = hc1*3 + vc1
        self.mul_const(C['E14'], C['E12'], 3)
        self.sumar(C['E14'], C['E13'])
        self.leer_arr('SGN_CTX', C['E14'], out_ctx)
        self.leer_arr('SGN_XOR', C['E14'], out_xor)

    def _ctx_mag(self, out):
        C = self.C
        self.leer_arr('REF', C['IDXC'], C['E0'])
        self.no_cero(C['E0'], C['E1'])
        def ref_si():
            self.poner(out, 16)
        def ref_no():
            self._tiene_vecino_sig(C['E2'])
            def hay():
                self.poner(out, 15)
            def no_hay():
                self.poner(out, 14)
            self.si_celda(C['E2'], hay, no_hay)
        self.si_celda(C['E1'], ref_si, ref_no)

    # -- EBCOT: pasadas de bit-plane ----------------------------------------
    def _idx_de(self, xcell, ycell, out):
        C = self.C
        sh = self.C['sw_exp'] + 1
        sp = 1 << sh
        self.shift_left(ycell, sh, out)
        self.sumar_const(out, sp)
        self.sumar(out, xcell)
        self.sumar_const(out, 1)

    def _escribir_plano(self, idx, val):
        C = self.C
        self.igual_const(C['CBCOMP'], 0, C['E0'])
        self.si(C['E0'], lambda: self.escribir_arr('PL0', idx, val))
        if self.ncomp >= 2:
            self.igual_const(C['CBCOMP'], 1, C['E0'])
            self.si(C['E0'], lambda: self.escribir_arr('PL1', idx, val))
        if self.ncomp >= 3:
            self.igual_const(C['CBCOMP'], 2, C['E0'])
            self.si(C['E0'], lambda: self.escribir_arr('PL2', idx, val))

    def _new_sig(self):
        """Decodifica signo para la muestra actual (IDXC) y la marca."""
        C = self.C
        self._ctx_signo(C['CTXC'], C['XORC'])
        self.mq_dec(C['CTXC'], C['SGNV'])
        self.si(C['XORC'], lambda: self.es_cero(C['SGNV'], C['SGNV']))
        self.poner(C['E0'], 1)
        self.escribir_arr('SIG', C['IDXC'], C['E0'])
        self.escribir_arr('NEG', C['IDXC'], C['SGNV'])
        self.escribir_arr('MAG', C['IDXC'], C['BITV'])
        self.escribir_arr('OFF', C['IDXC'], C['BITV'])

    def emitir_ebcot(self):
        C = self.C
        self.poner(C['GIDX'], 0)
        self.while_recomp(C['LC2'],
                          lambda c: self._cond_lt_const_ok(
                              C['GIDX'], self.geo['NCB'], C['LC2']),
                          self._ebcot_cb_uno)

    def _ebcot_cb_uno(self):
        C = self.C
        self.leer_arr('CB_W', C['GIDX'], C['CBW'])
        self.leer_arr('CB_H', C['GIDX'], C['CBH'])
        self.leer_arr('CB_OR', C['GIDX'], C['CBOR'])
        self.leer_arr('CB_BASE', C['GIDX'], C['CBBASE'])
        self.leer_arr('CB_COMP', C['GIDX'], C['CBCOMP'])
        self.leer_arr('CB_NUMBPS', C['GIDX'], C['CBNUMBPS'])
        self.leer_arr('CB_NPAS', C['GIDX'], C['CBNPAS'])
        self.leer_arr('CB_START', C['GIDX'], C['CBSTART'])
        self.leer_arr('CB_LEN', C['GIDX'], C['CBLEN'])
        self.no_cero(C['CBNUMBPS'], C['E0'])
        self.no_cero(C['CBNPAS'], C['E1'])
        self.y_logico(C['E0'], C['E1'], C['E2'])
        self.es_cero(C['ERR'], C['E3'])
        self.y_logico(C['E2'], C['E3'], C['E0'])
        self.si(C['E0'], self._ebcot_cb_cuerpo)
        self.sumar_const(C['GIDX'], 1)

    def _ebcot_cb_cuerpo(self):
        C = self.C
        # limpiar matrices de muestras
        self.poner(C['IVAL'], 0)
        self.poner(C['IINIT'], 0)
        def clr():
            for nm in ('SIG', 'NEG', 'VIS', 'REF', 'MAG', 'OFF'):
                self.escribir_arr(nm, C['IINIT'], C['IVAL'])
            self.sumar_const(C['IINIT'], 1)
        self.repetir(self.geo['arr_muestras'], clr)
        self.mq_init_codeblock()
        # bucle de pasadas
        self.poner(C['PASS'], 0)
        self.poner(C['TIPO'], 0)
        self.copiar(C['PLANO'], C['CBNUMBPS'])
        self.restar_const(C['PLANO'], 1)
        self.while_recomp(C['LC3'],
                          lambda c: self._cond_lt_ok(C['PASS'],
                                                      C['CBNPAS'], C['LC3']),
                          self._ebcot_pasada_uno)
        self._ebcot_escribir_coefs()

    def _ebcot_pasada_uno(self):
        C = self.C
        self.leer_arr('POW2', C['PLANO'], C['BITV'])
        self.igual_const(C['TIPO'], 0, C['E0'])
        self.si(C['E0'], self._ebcot_cleanup)
        self.igual_const(C['TIPO'], 1, C['E0'])
        self.si(C['E0'], self._ebcot_spp)
        self.igual_const(C['TIPO'], 2, C['E0'])
        self.si(C['E0'], self._ebcot_mrp)
        # reset de contextos tras la pasada
        self.si(C['STY_RESET'], self.mq_reiniciar_contextos)
        # avanzar t / tipo / plano
        self.sumar_const(C['PASS'], 1)
        self.igual_const(C['TIPO'], 0, C['E0'])
        def es0():
            self.igual_const(C['PLANO'], 0, C['E1'])
            def p0():
                self.copiar(C['PASS'], C['CBNPAS'])
            def pn():
                self.restar_const(C['PLANO'], 1)
            self.si_celda(C['E1'], p0, pn)
            self.poner(C['TIPO'], 1)
        def no0():
            self.igual_const(C['TIPO'], 1, C['E0'])
            def es1():
                self.poner(C['TIPO'], 2)
            def es2():
                self.poner(C['TIPO'], 0)
            self.si_celda(C['E0'], es1, es2)
        self.si_celda(C['E0'], es0, no0)

    # -- pasada SPP ----------------------------------------------------------
    def _ebcot_spp(self):
        C = self.C
        self.poner(C['KSTRIPE'], 0)
        self.while_recomp(C['LC4'],
                          lambda c: self._cond_lt_ok(C['KSTRIPE'],
                                                      C['CBH'], C['LC4']),
                          self._spp_stripe)

    def _spp_stripe(self):
        C = self.C
        self.copiar(C['FILAS'], C['CBH'])
        self.restar(C['FILAS'], C['KSTRIPE'])
        self.cmp_ge_const(C['FILAS'], 5, C['E0'])
        def cap():
            self.poner(C['FILAS'], 4)
        self.si(C['E0'], cap)
        self.poner(C['XX'], 0)
        self.while_recomp(C['LC5'],
                          lambda c: self._cond_lt_ok(C['XX'],
                                                      C['CBW'], C['LC5']),
                          self._spp_col)
        self.sumar_const(C['KSTRIPE'], 4)

    def _spp_col(self):
        C = self.C
        self.poner(C['JJ'], 0)
        self.while_recomp(C['LC6'],
                          lambda c: self._cond_lt_ok(C['JJ'],
                                                      C['FILAS'], C['LC6']),
                          self._spp_sample)
        self.sumar_const(C['XX'], 1)

    def _spp_sample(self):
        C = self.C
        self.copiar(C['YY'], C['KSTRIPE'])
        self.sumar(C['YY'], C['JJ'])
        self._idx_de(C['XX'], C['YY'], C['IDXC'])
        self.leer_arr('SIG', C['IDXC'], C['E0'])
        self.leer_arr('VIS', C['IDXC'], C['E1'])
        self.copiar(C['E2'], C['E0'])
        self.sumar(C['E2'], C['E1'])
        self.no_cero(C['E2'], C['E3'])  # skip?
        def proceso():
            self._tiene_vecino_sig(C['E4'])
            def cuerpo():
                self._ctx_zc(C['CTXC'])
                self.mq_dec(C['CTXC'], C['VV'])
                self.si(C['VV'], self._new_sig)
                self.poner(C['E0'], 1)
                self.escribir_arr('VIS', C['IDXC'], C['E0'])
            self.si(C['E4'], cuerpo)
        self.si_falso(C['E3'], proceso)
        self.sumar_const(C['JJ'], 1)

    # -- pasada MRP ----------------------------------------------------------
    def _ebcot_mrp(self):
        C = self.C
        self.poner(C['KSTRIPE'], 0)
        self.while_recomp(C['LC4'],
                          lambda c: self._cond_lt_ok(C['KSTRIPE'],
                                                      C['CBH'], C['LC4']),
                          self._mrp_stripe)

    def _mrp_stripe(self):
        C = self.C
        self.copiar(C['FILAS'], C['CBH'])
        self.restar(C['FILAS'], C['KSTRIPE'])
        self.cmp_ge_const(C['FILAS'], 5, C['E0'])
        def cap():
            self.poner(C['FILAS'], 4)
        self.si(C['E0'], cap)
        self.poner(C['XX'], 0)
        self.while_recomp(C['LC5'],
                          lambda c: self._cond_lt_ok(C['XX'],
                                                      C['CBW'], C['LC5']),
                          self._mrp_col)
        self.sumar_const(C['KSTRIPE'], 4)

    def _mrp_col(self):
        C = self.C
        self.poner(C['JJ'], 0)
        self.while_recomp(C['LC6'],
                          lambda c: self._cond_lt_ok(C['JJ'],
                                                      C['FILAS'], C['LC6']),
                          self._mrp_sample)
        self.sumar_const(C['XX'], 1)

    def _mrp_sample(self):
        C = self.C
        self.copiar(C['YY'], C['KSTRIPE'])
        self.sumar(C['YY'], C['JJ'])
        self._idx_de(C['XX'], C['YY'], C['IDXC'])
        self.leer_arr('SIG', C['IDXC'], C['E0'])
        self.leer_arr('VIS', C['IDXC'], C['E1'])
        self.es_cero(C['E0'], C['E2'])  # no sig
        self.no_cero(C['E1'], C['E3'])  # visitado
        self.copiar(C['E4'], C['E2'])
        self.sumar(C['E4'], C['E3'])
        self.no_cero(C['E4'], C['E5'])
        def proceso():
            self._ctx_mag(C['CTXC'])
            self.mq_dec(C['CTXC'], C['VV'])
            def refina():
                self.leer_arr('MAG', C['IDXC'], C['E0'])
                self.sumar(C['E0'], C['BITV'])
                self.escribir_arr('MAG', C['IDXC'], C['E0'])
            self.si(C['VV'], refina)
            self.escribir_arr('OFF', C['IDXC'], C['BITV'])
            self.poner(C['E0'], 1)
            self.escribir_arr('REF', C['IDXC'], C['E0'])
        self.si_falso(C['E5'], proceso)
        self.sumar_const(C['JJ'], 1)

    # -- pasada de limpieza --------------------------------------------------
    def _ebcot_cleanup(self):
        C = self.C
        self.poner(C['KSTRIPE'], 0)
        self.while_recomp(C['LC4'],
                          lambda c: self._cond_lt_ok(C['KSTRIPE'],
                                                      C['CBH'], C['LC4']),
                          self._cleanup_stripe)
        self.si(C['STY_SEG'], self._ebcot_segsym)
        # visitado = 0
        self.poner(C['IVAL'], 0)
        self.poner(C['IINIT'], 0)
        def clr():
            self.escribir_arr('VIS', C['IINIT'], C['IVAL'])
            self.sumar_const(C['IINIT'], 1)
        self.repetir(self.geo['arr_muestras'], clr)

    def _ebcot_segsym(self):
        C = self.C
        self.poner(C['TEMP0'], 4)
        def paso():
            self.poner(C['CTXC'], 18)
            self.mq_dec(C['CTXC'], C['VV'])
            self.b.sub(C['TEMP0'], 1)
        self.b.while_(C['TEMP0'], paso)

    def _cleanup_stripe(self):
        C = self.C
        self.copiar(C['FILAS'], C['CBH'])
        self.restar(C['FILAS'], C['KSTRIPE'])
        self.cmp_ge_const(C['FILAS'], 5, C['E0'])
        def cap():
            self.poner(C['FILAS'], 4)
        self.si(C['E0'], cap)
        self.poner(C['XX'], 0)
        self.while_recomp(C['LC5'],
                          lambda c: self._cond_lt_ok(C['XX'],
                                                      C['CBW'], C['LC5']),
                          self._cleanup_col)
        self.sumar_const(C['KSTRIPE'], 4)

    def _limpieza_muestra(self):
        C = self.C
        self.leer_arr('SIG', C['IDXC'], C['E0'])
        self.leer_arr('VIS', C['IDXC'], C['E1'])
        self.copiar(C['E2'], C['E0'])
        self.sumar(C['E2'], C['E1'])
        self.no_cero(C['E2'], C['E3'])
        def proceso():
            self._ctx_zc(C['CTXC'])
            self.mq_dec(C['CTXC'], C['VV'])
            self.si(C['VV'], self._new_sig)
        self.si_falso(C['E3'], proceso)

    def _cleanup_col(self):
        C = self.C
        # FREEC = (FILAS == 4)
        self.igual_const(C['FILAS'], 4, C['FREEC'])
        # comprobar columna libre (4 filas) si FREEC
        def recomp_libre(c):
            self._cond_lt_ok(C['JJ'], C['FILAS'], c)
        # inicializar JJ=0 solo si FREEC
        def comprobar_libre():
            self.poner(C['JJ'], 0)
            def body_libre():
                self.copiar(C['YY'], C['KSTRIPE'])
                self.sumar(C['YY'], C['JJ'])
                self._idx_de(C['XX'], C['YY'], C['IDXC'])
                self.leer_arr('SIG', C['IDXC'], C['E0'])
                self.leer_arr('VIS', C['IDXC'], C['E1'])
                self.copiar(C['E2'], C['E0'])
                self.sumar(C['E2'], C['E1'])
                self.no_cero(C['E2'], C['E3'])
                self.si(C['E3'], lambda: self.poner(C['FREEC'], 0))
                self._tiene_vecino_sig(C['E4'])
                self.si(C['E4'], lambda: self.poner(C['FREEC'], 0))
                self.sumar_const(C['JJ'], 1)
            self.while_recomp(C['LC7'], recomp_libre, body_libre)
        self.si(C['FREEC'], comprobar_libre)
        def agg_si():
            self.poner(C['CTXC'], 17)
            self.mq_dec(C['CTXC'], C['VV'])
            def hay_run():
                self.poner(C['CTXC'], 18)
                self.mq_dec(C['CTXC'], C['E0'])
                self.mq_dec(C['CTXC'], C['E1'])
                self.doble(C['E0'])
                self.sumar(C['E0'], C['E1'])
                self.copiar(C['RLV'], C['E0'])
                self.copiar(C['JJ'], C['RLV'])
                def cond_run(c):
                    self._cond_lt_ok(C['JJ'], C['FILAS'], c)
                def body_run():
                    self.copiar(C['YY'], C['KSTRIPE'])
                    self.sumar(C['YY'], C['JJ'])
                    self._idx_de(C['XX'], C['YY'], C['IDXC'])
                    self.igual_celda(C['JJ'], C['RLV'], C['E2'])
                    def primero():
                        self.poner(C['E3'], 1)
                    def siguiente():
                        self._ctx_zc(C['CTXC'])
                        self.mq_dec(C['CTXC'], C['RCV'])
                        self.no_cero(C['RCV'], C['E3'])
                    self.si_celda(C['E2'], primero, siguiente)
                    self.si(C['E3'], self._new_sig)
                    self.sumar_const(C['JJ'], 1)
                self.while_recomp(C['LC6'], cond_run, body_run)
            self.si(C['VV'], hay_run)
        def agg_no():
            self.poner(C['JJ'], 0)
            def cond_n(c):
                self._cond_lt_ok(C['JJ'], C['FILAS'], c)
            def body_n():
                self.copiar(C['YY'], C['KSTRIPE'])
                self.sumar(C['YY'], C['JJ'])
                self._idx_de(C['XX'], C['YY'], C['IDXC'])
                self._limpieza_muestra()
                self.sumar_const(C['JJ'], 1)
            self.while_recomp(C['LC6'], cond_n, body_n)
        self.si_celda(C['FREEC'], agg_si, agg_no)
        self.sumar_const(C['XX'], 1)

    # -- escritura de coeficientes y siguiente codeblock ---------------------
    def _ebcot_escribir_coefs(self):
        C = self.C
        self.poner(C['YY'], 0)
        def cond_y(c):
            self._cond_lt_ok(C['YY'], C['CBH'], c)
        def body_y():
            self.poner(C['XX'], 0)
            def cond_x(c):
                self._cond_lt_ok(C['XX'], C['CBW'], c)
            def body_x():
                self._idx_de(C['XX'], C['YY'], C['IDXC'])
                self.leer_arr('SIG', C['IDXC'], C['E0'])
                self.si(C['E0'], self._write_sample)
                self.sumar_const(C['XX'], 1)
            self.while_recomp(C['LC5'], cond_x, body_x)
            self.sumar_const(C['YY'], 1)
        self.while_recomp(C['LC4'], cond_y, body_y)

    def _write_sample(self):
        C = self.C
        self.leer_arr('MAG', C['IDXC'], C['E1'])
        self.leer_arr('OFF', C['IDXC'], C['E2'])
        self.shr(C['E2'], 1, C['AR_Q'], C['AR_R'])
        self.sumar(C['E1'], C['AR_Q'])
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        # saturar a BIAS-1 (evita celdas enormes con streams hostiles)
        self.shr(C['E1'], 16, C['AR_Q'], C['AR_R'])
        self.no_cero(C['AR_Q'], C['E3'])
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        def sat16():
            self.poner(C['E1'], _BIAS_JPX - 1)
        self.si(C['E3'], sat16)
        self.cmp_ge_const(C['E1'], _BIAS_JPX, C['E3'])
        def satb():
            self.poner(C['E1'], _BIAS_JPX - 1)
        self.si(C['E3'], satb)
        self.leer_arr('NEG', C['IDXC'], C['E4'])
        self.poner(C['E5'], _BIAS_JPX)
        self.igual_const(C['E4'], 0, C['E6'])
        def pos():
            self.sumar(C['E5'], C['E1'])
        def neg():
            self.restar(C['E5'], C['E1'])
        self.si_celda(C['E6'], pos, neg)
        self.mul_const(C['E7'], C['YY'], self.W)
        self.sumar(C['E7'], C['XX'])
        self.sumar(C['E7'], C['CBBASE'])
        self._escribir_plano(C['E7'], C['E5'])

    # -- DWT 5/3 inversa cas=0 (origen 0) -----------------------------------
    def _loop_const(self, idx, n, cond, body):
        C = self.C
        self.poner(idx, 0)
        def recomp(c):
            self.cmp_lt_const(idx, int(n), c)
        def paso():
            body()
            self.sumar_const(idx, 1)
        self.while_recomp(cond, recomp, paso)

    def _clamp_sesgado(self, cell):
        """Acota cell (valor sesgado) a [0, 2*BIAS] detectando wrap."""
        C = self.C
        self.shr(cell, 16, C['AR_Q'], C['AR_R'])
        self.no_cero(C['AR_Q'], C['DW_SRC1'])
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        def a_cero():
            self.poner(cell, 0)
        self.si(C['DW_SRC1'], a_cero)
        self.cmp_ge_const(cell, 2 * _BIAS_JPX + 1, C['DW_SRC1'])
        def a_max():
            self.poner(cell, 2 * _BIAS_JPX)
        self.si(C['DW_SRC1'], a_max)

    def _dwt_1d_cas0(self, sn, dn, low_loader, high_loader, out_storer):
        C = self.C
        b = self.b
        if dn == 0:
            self.poner(C['DW_I'], 0)
            low_loader(C['DW_I'], C['E0'])
            self.poner(C['DW_POS'], 0)
            out_storer(C['DW_POS'], C['E0'])
            return
        # copiar low -> SBUF
        def body_low():
            low_loader(C['DW_I'], C['E0'])
            self.escribir_arr('SBUF', C['DW_I'], C['E0'])
        self._loop_const(C['DW_I'], sn, C['LC3'], body_low)
        # copiar high -> DBUF
        def body_high():
            high_loader(C['DW_I'], C['E0'])
            self.escribir_arr('DBUF', C['DW_I'], C['E0'])
        self._loop_const(C['DW_I'], dn, C['LC3'], body_high)
        # actualizar S
        def body_s():
            self.igual_const(C['DW_I'], 0, C['E0'])
            def dl0():
                self.poner(C['DW_J'], 0)
            def dln():
                self.copiar(C['DW_J'], C['DW_I'])
                self.restar_const(C['DW_J'], 1)
            self.si_celda(C['E0'], dl0, dln)
            self.leer_arr('DBUF', C['DW_J'], C['E1'])
            self.copiar(C['E2'], C['DW_I'])
            self.cmp_ge_const(C['DW_I'], dn, C['E0'])
            def drn():
                self.poner(C['E2'], dn - 1)
            self.si(C['E0'], drn)
            self.leer_arr('DBUF', C['E2'], C['E3'])
            self.copiar(C['E4'], C['E1'])
            self.sumar(C['E4'], C['E3'])
            self.sumar_const(C['E4'], 2)
            self.shr(C['E4'], 2, C['AR_Q'], C['AR_R'])
            self.copiar(C['E5'], C['AR_Q'])
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.sumar_const(C['E5'], _BIAS_JPX // 2)
            self.leer_arr('SBUF', C['DW_I'], C['E6'])
            self.sumar_const(C['E6'], _BIAS_JPX)
            self.restar(C['E6'], C['E5'])
            self._clamp_sesgado(C['E6'])
            self.escribir_arr('SBUF', C['DW_I'], C['E6'])
        self._loop_const(C['DW_I'], sn, C['LC3'], body_s)
        # actualizar D
        def body_d():
            self.copiar(C['E1'], C['DW_I'])
            self.copiar(C['E2'], C['DW_I'])
            self.sumar_const(C['E2'], 1)
            self.cmp_ge_const(C['E2'], sn, C['E0'])
            def srcap():
                self.poner(C['E2'], sn - 1)
            self.si(C['E0'], srcap)
            self.leer_arr('SBUF', C['E1'], C['E3'])
            self.leer_arr('SBUF', C['E2'], C['E4'])
            self.copiar(C['E5'], C['E3'])
            self.sumar(C['E5'], C['E4'])
            self.shr(C['E5'], 1, C['AR_Q'], C['AR_R'])
            self.copiar(C['E6'], C['AR_Q'])
            b.clear(C['AR_Q'])
            b.clear(C['AR_R'])
            self.leer_arr('DBUF', C['DW_I'], C['E7'])
            self.sumar(C['E7'], C['E6'])
            self.restar_const(C['E7'], _BIAS_JPX)
            self._clamp_sesgado(C['E7'])
            self.escribir_arr('DBUF', C['DW_I'], C['E7'])
        self._loop_const(C['DW_I'], dn, C['LC3'], body_d)
        # intercalar en destino: pos=2i (S), 2i+1 (D)
        def body_wl():
            self.leer_arr('SBUF', C['DW_I'], C['E0'])
            self.copiar(C['DW_POS'], C['DW_I'])
            self.doble(C['DW_POS'])
            out_storer(C['DW_POS'], C['E0'])
        self._loop_const(C['DW_I'], sn, C['LC3'], body_wl)
        def body_wd():
            self.leer_arr('DBUF', C['DW_I'], C['E0'])
            self.copiar(C['DW_POS'], C['DW_I'])
            self.doble(C['DW_POS'])
            self.sumar_const(C['DW_POS'], 1)
            out_storer(C['DW_POS'], C['E0'])
        self._loop_const(C['DW_I'], dn, C['LC3'], body_wd)

    def emitir_dwt_todo(self):
        C = self.C
        for c in range(self.ncomp):
            self._dwt_componente(c)

    def _dwt_componente(self, c):
        C = self.C
        pl = 'PL%d' % c
        geo = self.geo
        for r in range(1, self.nres):
            pw = geo['res_w'][r - 1]
            ph = geo['res_h'][r - 1]
            rw = geo['res_w'][r]
            rh = geo['res_h'][r]
            hx = rw - pw
            hy = rh - ph
            # horizontal: filas y=0..rh-1; low en x=0..pw-1, high en x=pw..rw-1
            def low_h(i, out, pl=pl, pw=pw):
                self.copiar(C['DW_ADDR'], C['DW_ROW'])
                self.sumar(C['DW_ADDR'], i)
                self.leer_arr(pl, C['DW_ADDR'], out)
            def high_h(i, out, pl=pl, pw=pw):
                self.copiar(C['DW_ADDR'], C['DW_ROW'])
                self.sumar(C['DW_ADDR'], i)
                self.sumar_const(C['DW_ADDR'], pw)
                self.leer_arr(pl, C['DW_ADDR'], out)
            def store_h(pos, val):
                self.copiar(C['DW_ADDR'], C['DW_ROW'])
                self.sumar(C['DW_ADDR'], pos)
                self.escribir_arr('AUX', C['DW_ADDR'], val)
            def body_row():
                self.mul_const(C['DW_ROW'], C['DW_Y'], self.W)
                self._dwt_1d_cas0(pw, hx, low_h, high_h, store_h)
            self._loop_const(C['DW_Y'], rh, C['LC4'], body_row)
            # vertical: columnas x=0..rw-1; low en y=0..ph-1, high en y=ph..rh-1
            def low_v(i, out):
                self.mul_const(C['DW_ADDR'], i, self.W)
                self.sumar(C['DW_ADDR'], C['DW_X'])
                self.leer_arr('AUX', C['DW_ADDR'], out)
            def high_v(i, out, ph=ph):
                self.copiar(C['DW_U1'], i)
                self.sumar_const(C['DW_U1'], ph)
                self.mul_const(C['DW_ADDR'], C['DW_U1'], self.W)
                self.sumar(C['DW_ADDR'], C['DW_X'])
                self.leer_arr('AUX', C['DW_ADDR'], out)
            def store_v(pos, val, pl=pl):
                self.mul_const(C['DW_ADDR'], pos, self.W)
                self.sumar(C['DW_ADDR'], C['DW_X'])
                self.escribir_arr(pl, C['DW_ADDR'], val)
            def body_col():
                self._dwt_1d_cas0(ph, hy, low_v, high_v, store_v)
            self._loop_const(C['DW_X'], rw, C['LC4'], body_col)

    # -- conversion a bytes y salida ----------------------------------------
    def _convertir_byte(self, ubias, out):
        C = self.C
        self.poner(C['E1'], 0)
        self.shr(ubias, 11, C['AR_Q'], C['AR_R'])
        self.no_cero(C['AR_Q'], C['E0'])
        self.b.clear(C['AR_Q'])
        self.b.clear(C['AR_R'])
        def positivo():
            self.copiar(C['E1'], ubias)
            self.restar_const(C['E1'], _C_BIAS)
        self.si(C['E0'], positivo)
        self.cmp_ge_const(C['E1'], 256, C['E2'])
        def sat():
            self.poner(C['E1'], 255)
        self.si(C['E2'], sat)
        self.copiar(out, C['E1'])

    def emitir_salida(self):
        C = self.C
        self.si_ok(self._salida_cuerpo)

    def _salida_cuerpo(self):
        C = self.C
        self.poner(C['OUTBY'], 0)
        def body():
            if self.ncomp == 1:
                self.leer_arr('PL0', C['OUTI'], C['OUTU'])
                self._clamp_sesgado(C['OUTU'])
                self._convertir_byte(C['OUTU'], C['OUTT'])
                self.escribir_buf(self.dst, C['OUTBY'], C['OUTT'])
                self.sumar_const(C['OUTBY'], 1)
            elif self.mct:
                self.leer_arr('PL0', C['OUTI'], C['OUTU'])
                self.leer_arr('PL1', C['OUTI'], C['OUTU1'])
                self.leer_arr('PL2', C['OUTI'], C['OUTU2'])
                # term = ((Cb+Cr)>>2) sesgado = ((uCb+uCr)>>2) + BIAS/2
                self.copiar(C['OUTD'], C['OUTU1'])
                self.sumar(C['OUTD'], C['OUTU2'])
                self.shr(C['OUTD'], 2, C['AR_Q'], C['AR_R'])
                self.copiar(C['OUTD'], C['AR_Q'])
                self.b.clear(C['AR_Q'])
                self.b.clear(C['AR_R'])
                self.sumar_const(C['OUTD'], _BIAS_JPX // 2)
                # G = Y + BIAS - term
                self.copiar(C['OUTG'], C['OUTU'])
                self.sumar_const(C['OUTG'], _BIAS_JPX)
                self.restar(C['OUTG'], C['OUTD'])
                self._clamp_sesgado(C['OUTG'])
                # R = Cr + G - BIAS
                self.copiar(C['OUTR'], C['OUTU2'])
                self.sumar(C['OUTR'], C['OUTG'])
                self.restar_const(C['OUTR'], _BIAS_JPX)
                self._clamp_sesgado(C['OUTR'])
                # B = Cb + G - BIAS
                self.copiar(C['OUTB'], C['OUTU1'])
                self.sumar(C['OUTB'], C['OUTG'])
                self.restar_const(C['OUTB'], _BIAS_JPX)
                self._clamp_sesgado(C['OUTB'])
                self._convertir_byte(C['OUTR'], C['OUTT'])
                self.escribir_buf(self.dst, C['OUTBY'], C['OUTT'])
                self.sumar_const(C['OUTBY'], 1)
                self._convertir_byte(C['OUTG'], C['OUTT'])
                self.escribir_buf(self.dst, C['OUTBY'], C['OUTT'])
                self.sumar_const(C['OUTBY'], 1)
                self._convertir_byte(C['OUTB'], C['OUTT'])
                self.escribir_buf(self.dst, C['OUTBY'], C['OUTT'])
                self.sumar_const(C['OUTBY'], 1)
            else:
                for ci in range(3):
                    self.leer_arr('PL%d' % ci, C['OUTI'], C['OUTU'])
                    self._clamp_sesgado(C['OUTU'])
                    self._convertir_byte(C['OUTU'], C['OUTT'])
                    self.escribir_buf(self.dst, C['OUTBY'], C['OUTT'])
                    self.sumar_const(C['OUTBY'], 1)
        self._loop_const(C['OUTI'], self.W * self.H, C['LC3'], body)
        self.poner(self.out_len, self.C['bytes_salida'])


class _BFRecolector(__import__('bfasm').BF):
    """BF plano que solo registra las transiciones de puntero entre celdas."""

    def __init__(self):
        super().__init__()
        self.aristas = {}

    def at(self, addr):
        if self.pos != addr:
            k = (self.pos, addr)
            self.aristas[k] = self.aristas.get(k, 0) + 1
        self.pos = addr

    def _atf(self, p):
        self.pos = p

    def emit(self, s):
        pass

    def raw(self, s):
        for ch in s:
            if ch == '>':
                self.pos += 1
            elif ch == '<':
                self.pos -= 1


def _optimizar_layout_jpx(C, aristas, start):
    """Recoloca escalares y bloques de matriz (tam+6 celdas rigidas) para
    acortar los saltos >/< del BF emitido.  Conserva TAM_TRABAJO."""
    from bfasm import optimizar_layout
    escalares = list(C.get('_todos_escalares', []))
    old_scalar = {n: C[n] for n in escalares}
    old_a_nodo_scalar = {C[n]: i for i, n in enumerate(escalares)}
    bloques = []  # (nombre, old_start, size, nodo)
    old_range = []
    n0 = len(escalares)
    for j, (nombre, (st, size)) in enumerate(C['_BLOQUES'].items()):
        nodo = n0 + j
        bloques.append((nombre, st, size, nodo))
        old_range.append((st, st + size, nodo))
    old_range.sort()
    import bisect
    starts = [r[0] for r in old_range]
    def buscar_nodo(addr):
        v = old_a_nodo_scalar.get(addr)
        if v is not None:
            return v
        i = bisect.bisect_right(starts, addr) - 1
        if i >= 0:
            st, fin, nodo = old_range[i]
            if st <= addr < fin:
                return nodo
        return None
    nodos = n0 + len(bloques)
    sizes = [1] * n0 + [b[2] for b in bloques]
    adj = [dict() for _ in range(nodos)]
    trans = {}
    for (u, v), w in aristas.items():
        nu = buscar_nodo(u)
        nv = buscar_nodo(v)
        if nu is None or nv is None or nu == nv:
            continue
        a, b = (nu, nv) if nu < nv else (nv, nu)
        trans[(a, b)] = trans.get((a, b), 0) + w
        adj[nu][nv] = adj[nu].get(nv, 0) + w
        adj[nv][nu] = adj[nv].get(nu, 0) + w
    # orden inicial espectral
    rank = optimizar_layout(trans, pasadas_espectrales=160,
                            pasadas_locales=50)
    presentes = sorted(rank, key=lambda u: rank[u])
    vistos = set(presentes)
    for u in range(nodos):
        if u not in vistos:
            presentes.append(u)
    order = presentes
    # centros segun tamanos
    centers = [0.0] * nodos
    p = 0.0
    for u in order:
        centers[u] = p + sizes[u] * 0.5
        p += sizes[u]
    # busqueda local por intercambios adyacentes (bloques rigidos)
    for _ in range(80):
        cambios = 0
        for rango in (range(len(order) - 1), range(len(order) - 2, -1, -1)):
            for i in rango:
                a = order[i]
                b = order[i + 1]
                ca = centers[a]
                cb = centers[b]
                sa = sizes[a]
                sb = sizes[b]
                ca2 = ca + sb
                cb2 = cb - sa
                delta = 0.0
                for k, w in adj[a].items():
                    if k == b:
                        continue
                    ck = centers[k]
                    delta += w * (abs(ca2 - ck) - abs(ca - ck))
                for k, w in adj[b].items():
                    if k == a:
                        continue
                    ck = centers[k]
                    delta += w * (abs(cb2 - ck) - abs(cb - ck))
                wab = adj[a].get(b, 0)
                if wab:
                    delta += wab * (abs(ca2 - cb2) - abs(ca - cb))
                if delta < -1e-9:
                    order[i], order[i + 1] = b, a
                    centers[b] = ca2
                    centers[a] = cb2
                    cambios += 1
        if not cambios:
            break
    # expandir
    cursor = start
    nuevos_sc = {}
    nuevos_bl = {}
    for u in order:
        if u < n0:
            nuevos_sc[escalares[u]] = cursor
            cursor += 1
        else:
            nombre, _st, size, _nodo = bloques[u - n0]
            nuevos_bl[nombre] = cursor
            cursor += size
    for nombre, addr in nuevos_sc.items():
        C[nombre] = addr
    for nombre, tam, _size, _nodo in [(b[0], C['N'][b[0]], b[2], b[3]) for b in bloques]:
        st = nuevos_bl[nombre]
        cor = st + 3
        tmp = cor + 1
        low = cor + 3
        base = cor + tam + 2
        C['COR'][nombre] = cor
        C['TMPA'][nombre] = tmp
        C['L'][nombre] = low
        C['B'][nombre] = base
        C['_BLOQUES'][nombre] = (st, tam + 6)
    C['TAM_TRABAJO'] = cursor - C['work']
    C['ESC_LOW'] = start


def _fases_jpx(em):
    em.init_estado()
    em.init_dinamico()
    em.init_tablas()
    em.emitir_localizar()
    em.emitir_cabeceras()
    em.emitir_paquetes()
    em.emitir_ebcot()
    em.emitir_dwt_todo()
    em.emitir_salida()


def emitir_jpx_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
                  ancho, alto, ncomp=1, nres=1, cbw_exp=6, cbh_exp=6,
                  mct=0, salida=None, err=None,
                  bpc=8, transformada=1, capas=1, progresion=0,
                  espacio_color=None,
                  limite_pixeles=LIMITE_PIXELES_DEFECTO):
    """Emite un decodificador JPX/JPEG2000 real en BF puro (8 órdenes).

    Contrato (como `filtros.py`/`jpeg.py`): `src` es un buffer contiguo de
    bytes con el stream JP2/J2K completo; `src_len` es la celda con su
    longitud.  La salida 8 bpc empaquetada se escribe contigua en `dst`
    (gris 1 byte/píxel con `salida='muestras'`, RGB intercalado 3 bytes/píxel
    con `salida='rgb'`) y su longitud total en `out_len` (0 si hay error).
    `work` es una zona contigua de al menos `TAM_TRABAJO` celdas y `cap`
    acota entrada y salida (<= 60000).

    Parámetros estáticos (los da `parametros_jpx_pdf(datos)` leyendo solo las
    cabeceras en Python, sin decodificar píxeles): `ancho`, `alto`, `ncomp`
    (1 o 3), `nres`, `cbw_exp`, `cbh_exp`, `mct` y `salida`.  El BF valida en
    runtime SIZ/COD/QCD contra estos valores y decodifica EBCOT/MQ, la
    inversa 5/3, la RCT inversa si `mct=1`, el desplazamiento DC y el empaque
    de bytes.  Lo que no cubre este primer camino BF se rechaza con
    `ERR = JX_ERR_NO_SOPORTADO` o lanza `NotImplementedError`/`JpxNoSoportado`
    al inspeccionar: 9/7, cuantización escalar, varios tiles/tile-parts,
    progresiones distintas de LRCP, varias capas, precintos explícitos,
    SOP/EPH, 16 bits, submuestreo, BYPASS/TERMALL/VSC/HT, SYCC/paleta.
    """
    _comprobar_bf_jpx(b)
    if bpc != 8:
        raise JpxNoSoportado('BF solo admite 8 bpc')
    if transformada != 1:
        raise JpxNoSoportado('BF solo admite transformada 5/3 reversible')
    if capas != 1:
        raise JpxNoSoportado('BF solo admite 1 capa')
    if progresion != 0:
        raise JpxNoSoportado('BF solo admite progresión LRCP')
    if work < 8:
        raise ValueError('work debe ser >= 8')
    if ancho < 1 or alto < 1:
        raise ValueError('ancho y alto deben ser positivos')
    if ncomp == 1:
        mct = 0
    if limite_pixeles is not None and ancho * alto > limite_pixeles:
        raise JpxError('la imagen excede limite_pixeles (%d > %d)'
                       % (ancho * alto, limite_pixeles))
    if err is not None:
        pass
    C = _construir_jpx(ancho, alto, ncomp, nres, cbw_exp, cbh_exp, mct,
                       salida, work, cap)
    C['out_len'] = out_len
    start = C['ESC_LOW']
    rec = _BFRecolector()
    em_d = _EmisorX(rec, C, src, src_len, dst, out_len)
    _fases_jpx(em_d)
    _optimizar_layout_jpx(C, rec.aristas, start)
    em = _EmisorX(b, C, src, src_len, dst, out_len)
    _fases_jpx(em)
    if err is not None:
        em.copiar(err, C['ERR'])
    return C


def emitir_jpxdecode_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
                        parametros, err=None):
    """Puente directo `/Filter /JPXDecode` -> `emitir_jpx_bf`."""
    p = dict(parametros)
    return emitir_jpx_bf(b, src=src, src_len=src_len, dst=dst,
                         out_len=out_len, work=work, cap=cap, err=err, **p)


def emitir_decodificador_jpx_bf(b, **kw):
    """Alias de `emitir_jpx_bf` para el integrador."""
    return emitir_jpx_bf(b, **kw)


def parametros_jpx_pdf(datos=None, *, color_space=None, decode_parms=None,
                       ancho=None, alto=None, ncomp=None, nres=None,
                       cbw_exp=None, cbh_exp=None, mct=None, salida=None,
                       limite_pixeles=LIMITE_PIXELES_DEFECTO):
    """Inspecciona solo cabeceras JP2/J2K y devuelve parámetros de BF.

    Si `datos` es None se usan los valores pasados a mano; si es un stream
    JP2/J2K se leen SIZ/COD/QCD (sin decodificar paquetes ni píxeles) y se
    comprueba que el camino BF real lo soporta (si no, `JpxNoSoportado`).
    El dict resultante sirve como `**parametros` de `emitir_jpxdecode_bf`.
    """
    out = {
        'ancho': ancho, 'alto': alto, 'ncomp': ncomp if ncomp is not None else 1,
        'nres': nres if nres is not None else 1,
        'cbw_exp': cbw_exp if cbw_exp is not None else 6,
        'cbh_exp': cbh_exp if cbh_exp is not None else 6,
        'mct': mct if mct is not None else 0,
        'salida': salida, 'limite_pixeles': limite_pixeles,
    }
    if datos is not None:
        cs_bytes, info = extraer_codestream(datos)
        cs = parsear_codestream(cs_bytes)
        siz = cs.siz
        cod = cs.cod
        if cod is None or siz is None or cs.qcd is None:
            raise JpxError('faltan SIZ/COD/QCD')
        for m, _ in cs.main_markers:
            if m in (M_COC, M_QCC, M_RGN, M_POC, M_PPM, M_PPT):
                raise JpxNoSoportado('marcador %02X no soportado en BF' % m)
        ncomp_s = siz['csiz']
        if ncomp_s not in (1, 3):
            raise JpxNoSoportado('BF solo admite 1 o 3 componentes (Csiz=%d)'
                                 % ncomp_s)
        if siz['xosiz'] != 0 or siz['yosiz'] != 0:
            raise JpxNoSoportado('origen de imagen distinto de 0')
        W = siz['xsiz'] - siz['xosiz']
        H = siz['ysiz'] - siz['yosiz']
        if W <= 0 or H <= 0:
            raise JpxError('dimensiones nulas')
        if (siz['xtsiz'] < siz['xsiz'] or siz['ytsiz'] < siz['ysiz'] or
                siz['xtosiz'] != 0 or siz['ytosiz'] != 0):
            raise JpxNoSoportado('BF solo admite un tile que cubre la imagen')
        if len(cs.orden_tiles) != 1:
            raise JpxNoSoportado('BF solo admite un tile (hay %d)'
                                 % len(cs.orden_tiles))
        tile = cs.tiles[cs.orden_tiles[0]]
        for m, _ in tile.cabeceras:
            if m in (M_COD, M_COC, M_QCD, M_QCC, M_POC, M_PPT):
                raise JpxNoSoportado('cabecera de tile con %02X en BF' % m)
        for csz in siz['comps']:
            if csz.ssiz != 8 or csz.firmado:
                raise JpxNoSoportado('BF solo admite componentes de 8 bpc '
                                     'sin signo')
            if csz.xrsiz != 1 or csz.yrsiz != 1:
                raise JpxNoSoportado('BF no admite submuestreo de componentes')
        if (cod.scod & 0x07) != 0:
            raise JpxNoSoportado('BF no admite precintos/SOP/EPH (scod=0x%02x)'
                                 % cod.scod)
        if cod.progresion != 0:
            raise JpxNoSoportado('BF solo implementa progresión LRCP')
        if cod.capas != 1:
            raise JpxNoSoportado('BF solo implementa 1 capa')
        if cod.transformada != 1:
            raise JpxNoSoportado('BF solo implementa transformada 5/3 '
                                 'reversible (9/7 pendiente)')
        if cod.cblksty not in (0, 2, 32, 34):
            raise JpxNoSoportado('estilo de codeblock 0x%02x no soportado '
                                 'en BF' % cod.cblksty)
        qnt, guard, pasos = cs.qcd
        if qnt != 0:
            raise JpxNoSoportado('BF solo admite QCD sin cuantización '
                                 '(qntsty=0)')
        nq = 1 + 3 * (cod.nres - 1)
        if len(pasos) < nq:
            raise JpxError('QCD con menos pasos que bandas')
        if info.pclr or info.cmap:
            raise JpxNoSoportado('paleta PCLR/CMAP no soportada en BF')
        enum = info.colr.get('enumerado') if info.colr else None
        if ncomp_s == 3 and enum == 18 and not cod.mct:
            raise JpxNoSoportado('sYCC sin MCT no soportado en BF')
        out.update({
            'ancho': W, 'alto': H, 'ncomp': ncomp_s,
            'nres': cod.nres, 'cbw_exp': cod.cbw_exp,
            'cbh_exp': cod.cbh_exp, 'mct': int(bool(cod.mct)) if ncomp_s == 3 else 0,
            'salida': salida if salida is not None else
                      ('rgb' if ncomp_s == 3 else 'muestras'),
            'limite_pixeles': limite_pixeles,
            'bpc': 8, 'transformada': 1, 'capas': 1,
            'progresion': 0, 'espacio_color': {1: 'gray', 3: 'rgb'}.get(ncomp_s),
        })
    else:
        if out['ancho'] is None or out['alto'] is None:
            raise ValueError('parametros_jpx_pdf requiere datos o ancho/alto')
        if out['ncomp'] == 1:
            out['mct'] = 0
        if out['salida'] is None:
            out['salida'] = 'rgb' if out['ncomp'] == 3 else 'muestras'
    if color_space:
        cs = str(color_space).strip().lstrip('/').upper()
        mapa = {'DEVICEGRAY': 1, 'G': 1, 'GRAY': 1, 'DEVICERGB': 3,
                'RGB': 3, 'CALRGB': 3}
        if cs in mapa and mapa[cs] != out['ncomp']:
            raise JpxNoSoportado('ColorSpace %s no coincide con Csiz=%d'
                                 % (color_space, out['ncomp']))
    return out


PLAN_BF_JPX = {
    'contrato': (
        'BF plano de 8 órdenes con celdas de 64 bits (bfasm.BF sin arena, '
        'mapa, hueco ni solo); matrices en dialecto inverso de indice.py; '
        'src/dst buffers contiguos con corredor derecho; work a cero.'),
    'camino_real': (
        'Localiza J2K crudo o caja jp2c; valida SIZ/COD/QCD en runtime; lee '
        'tile hasta SOD; parsea cabeceras de paquete con lector de bits '
        'MSB regla 0xFF, tag trees de inclusión/IMSB, numpasses, código de '
        'coma y longitudes; decodifica codeblocks con EBCOT/MQ de 19 '
        'contextos y tabla QE de 47 estados; inversa DWT 5/3 2D en sitio '
        'por componente; RCT inversa si mct=1; DC +128; clamp; salida 8 '
        'bpc gris o RGB intercalado.'),
    'pendiente': (
        '9/7 irreversible y QCD qntsty 1/2; varios tiles/tile-parts; '
        'progresiones RLCP/RPCL/PCRL/CPRL y varias capas; precintos '
        'explícitos (scod bit 0); SOP/EPH; 16 bits y submuestreo de '
        'componentes; estilos BYPASS/LAZY, TERMALL, VSC, HT/HTMIXED; '
        'SYCC, paleta PCLR/CMAP y espacios ICC.'),
    'presupuesto': (
        'cap <= 60000; todas las longitudes/índices < 2^16; limite_pixeles '
        'por defecto 65536; matrices de muestra con borde acolchado '
        '(sx+2)*(sy+2) y planos ncomp*W*H + AUX W*H; codeblocks de hasta '
        '64x64 habituales.'),
}
