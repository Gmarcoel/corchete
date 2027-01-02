"""Fuentes PDF embebidas en el camino runtime de contenido de Corchete.

Conecta ``Tf`` con los diccionarios reales ``/Resources /Font`` del PDF y
resuelve en runtime subtipo, ``/FontBBox``, anchos y ``/FontMatrix``.  La
codificacion simple (Standard/WinAnsi/MacRoman y ``/Differences``) se tabula
en arena, y Type3 localiza su ``/CharProcs`` por nombre para ejecutarlo como
pseudo-Form (ver lector.py).  TrueType/CFF/Type1 conservan la caja de bbox
como respaldo; los contornos reales TrueType/CFF viven en
``fuentes_contornos_runtime.py``.  Sustituye la sustitucion Helvetica 8x8
cuando el recurso ``/Font`` existe y conserva el camino 8x8 para PDFs sin
fuente embebida.

Lecturas runtime (BF puro; nada del PDF se precomputa en Python)
----------------------------------------------------------------
* ``/Resources /Font`` activo (pagina o Form) por nombre capturado en ``Tf``
  (hash mod 251 + longitud de ``color_pdf.hash_nombre``).
* ``/Subtype`` (``Type3``, ``TrueType``, ``Type1``, ``Type0``); para Type0
  se entra en ``/DescendantFonts[0]``.
* ``/FontDescriptor /FontBBox`` (o ``/FontBBox`` de la fuente en Type3) con
  coma fija Q8.8; en Type3 se aplican el primer y cuarto numero de
  ``/FontMatrix`` (escala normalizada).
* ``/FontFile2`` y ``/FontFile3``, planos o con ``FlateDecode`` simple: los
  carga ``fuentes_contornos_runtime.py`` en la region de fuentes.
  ``/Length`` puede ser indirecto.  ``/FontFile`` solo se localiza.
* ``/FirstChar`` + ``/Widths`` (fuentes simples y Type3) o ``/DW`` (Type0):
  tabla de 256 celdas en la arena libre para el avance por codigo.
* Type0: los codigos de dos bytes (Identity-H) se emparejan en el bucle de
  texto con las celdas estaticas ``FR_CODE2``/``FR_HI_PEND``/``FR_HI_BYTE``.

Limites
-------
* Type3 ejecuta su CharProc como pseudo-Form (plano o Flate) con
  ``/FontMatrix``, ``/Resources`` y anchos; TrueType y CFF trazan su
  contorno real en ``fuentes_contornos_runtime.py``.  Type1 clasico sigue
  por la caja de bbox.
* De los nombres de ``/Differences`` cuentan los primeros 32 bytes.
* El estado de fuente no sube a la pila ``TQG`` de q/Q.
"""

from __future__ import annotations

import indice
import inflate
import pdfparse
import fuentes_estandar as _fe
from bfasm import BF
import texto_runtime

SCRATCH = 0

# Arena libre tras TXA_* (lector.py comprueba limites y no solape).
# Las tablas de la fuente en uso, donde fotos.py puede copiarlas.
FT_LOG = texto_runtime.TABLAS_LOG
FR_WTAB_LOG = FT_LOG
FR_BUF_LOG = pdfparse.FLUJO_LOG
FR_BUF_CAP = pdfparse.FLUJO_MAX
# Tablas de codificacion runtime (clave nombre hash251+251*len y Unicode).
FR_ENC_KEY_LOG = FT_LOG + 256
FR_ENC_UC_LOG = FT_LOG + 512
FR_CODE_GID = FT_LOG + 768
FR_TOUNI = FT_LOG + 1024

# Región de las fuentes incrustadas, tras el pintor (ver PIN_REGIONES en
# lector.py): los programas de fuente y los CIDToGIDMap ya descomprimidos, uno
# detrás de otro, y sus tablas.
FF_BUF_LOG = 200_000_000
FF_BUF_CAP = 24_000_000
FF_BUF_LLENO = 2_500_000        # pasado esto se empieza de nuevo
FF_RANURAS = 24
FF_CG_LOG = FF_BUF_LOG + FF_BUF_CAP             # código -> GID ya resuelto
FF_CLAVE_LOG = FF_CG_LOG + 256 * FF_RANURAS     # código -> clave de su nombre
FF_GNUM_LOG = FF_CLAVE_LOG + 256                # código -> N + 1 si es /gN
FF_BASE_LOG = FF_GNUM_LOG + 256                 # las claves: Standard, WinAnsi, Mac
FF_SID_LOG = FF_BASE_LOG + 3 * 256              # SID estándar de CFF -> clave
FF_MAC_LOG = FF_SID_LOG + 391                   # código Mac 128..255 -> Unicode
FF_XOR_LOG = FF_MAC_LOG + 128                   # a xor b de medios bytes
FF_POST_LOG = FF_XOR_LOG + 256                  # nombre estándar de post -> clave
FF_RES_LOG = FF_POST_LOG + 258                  # fuentes de reserva

# Celdas fijas extra (hueco estatico libre 8960..8998; por debajo de ARENA_LOG
# y por encima del bloque de trabajo FR_WORK_BASE 8856..8920).  Se mantienen
# fuera de _CELDAS para no romper los arneses que situan _CELDAS en 8616.
FR_EXTRA_BASE = 8960
_CELDAS_EXTRA = (
    'FR_FM_AS', 'FR_FM_AM', 'FR_FM_BS', 'FR_FM_BM', 'FR_FM_CS', 'FR_FM_CM',
    'FR_FM_DS', 'FR_FM_DM', 'FR_FM_ES', 'FR_FM_EM', 'FR_FM_FS', 'FR_FM_FM',
    'FR_CORCH', 'FR_ENC_POS', 'FR_ENC_FOUND', 'FR_ENC_POS2', 'FR_ENC_OK',
    'FR_ENC_CODE', 'FR_ENC_NAME_L', 'FR_ENC_NAME_H', 'FR_ENC_TMP',
    'FR_ENC_TMP2', 'FR_ENC_TMP3', 'FR_ENC_LOOP', 'FR_ENC_UC', 'FR_ENC_KEY',
    'FR_T3_RES', 'FR_T3_CP_OFF', 'FR_T3_CP_OK', 'FR_T3_CP_NUM',
    'FR_T3_CP_KEY', 'FR_T3_POS', 'FR_T3_FOUND', 'FR_T3_KIND', 'FR_T3_REF',
    'FR_T3_TMP', 'FR_T3_OBJ', 'FR_EXT_T0', 'FR_PUESTA', 'FR_PUESTA_T3',
)
assert FR_EXTRA_BASE + len(_CELDAS_EXTRA) <= 9000, len(_CELDAS_EXTRA)

import fuentes_type1 as _ft1_mod
import fuentes_ttf as _ftt_mod


# Orden Macintosh de los nombres de la tabla post (Apple y OpenType); los
# puestos 3 a 97 son los del ASCII
_ORDEN_MAC = ['.notdef', '.null', 'nonmarkingreturn'] + ['ascii'] * 95 + '''
Adieresis Aring Ccedilla Eacute Ntilde Odieresis Udieresis aacute agrave
acircumflex adieresis atilde aring ccedilla eacute egrave ecircumflex edieresis
iacute igrave icircumflex idieresis ntilde oacute ograve ocircumflex odieresis
otilde uacute ugrave ucircumflex udieresis dagger degree cent sterling section
bullet paragraph germandbls registered copyright trademark acute dieresis
notequal AE Oslash infinity plusminus lessequal greaterequal yen mu partialdiff
summation product pi integral ordfeminine ordmasculine Omega ae oslash
questiondown exclamdown logicalnot radical florin approxequal Delta
guillemotleft guillemotright ellipsis nonbreakingspace Agrave Atilde Otilde OE
oe endash emdash quotedblleft quotedblright quoteleft quoteright divide lozenge
ydieresis Ydieresis fraction currency guilsinglleft guilsinglright fi fl
daggerdbl periodcentered quotesinglbase quotedblbase perthousand Acircumflex
Ecircumflex Aacute Edieresis Egrave Iacute Icircumflex Idieresis Igrave Oacute
Ocircumflex apple Ograve Uacute Ucircumflex Ugrave dotlessi circumflex tilde
macron breve dotaccent ring cedilla hungarumlaut ogonek caron Lslash lslash
Scaron scaron Zcaron zcaron brokenbar Eth eth Yacute yacute Thorn thorn minus
multiply onesuperior twosuperior threesuperior onehalf onequarter threequarters
franc Gbreve gbreve Idotaccent Scedilla scedilla Cacute cacute Ccaron ccaron
dcroat'''.split()
assert len(_ORDEN_MAC) == 258

import fotos
import fuentes_reserva as _reserva
FF_FIN = FF_RES_LOG + _reserva.CELDAS           # y una celda de paso
FF_ANCHO_LOG = 110_000_000                      # CID -> avance (ver guarda_ancho)
FF_ANCHO_FIN = FF_ANCHO_LOG + fotos.FOTOS * fotos.BANCO


def constantes_ff():
    """(dirección, valor) de las tablas fijas de las fuentes incrustadas."""
    out = []
    for k, nombre in enumerate(('StandardEncoding', 'WinAnsiEncoding',
                                'MacRomanEncoding')):
        for cod, g in enumerate(_fe.ENCODINGS[nombre]):
            if g:
                out.append((FF_BASE_LOG + 256 * k + cod,
                            _fe.clave_nombre(_fe.GLIFOS[g - 1])))
    for sid, nombre in enumerate(_ftt_mod._CADENAS_ESTANDAR):
        out.append((FF_SID_LOG + sid, _fe.clave_nombre(nombre)))
    for cod in range(128, 256):
        out.append((FF_MAC_LOG + cod - 128,
                    ord(bytes([cod]).decode('mac_roman'))))
    for i, nombre in enumerate(_ORDEN_MAC):
        if nombre == 'ascii':
            nombre = _fe.GLIFOS[_fe.ENCODINGS['WinAnsiEncoding'][i + 29] - 1]
        out.append((FF_POST_LOG + i, _fe.clave_nombre(nombre)))
    out += [(FF_XOR_LOG + a, (a >> 4) ^ (a & 15)) for a in range(256)]
    return out


def _hash251_nombre(datos):
    """Hash mod 251 de lector.py/pdfparse (h = (5*h + ch) mod 251)."""
    if isinstance(datos, str):
        datos = datos.encode('latin-1', 'replace')
    h = 0
    for ch in datos:
        h = (5 * h + ch) % 251
    return h


def _clave_nombre(nombre):
    datos = nombre.encode('latin-1', 'replace') if isinstance(nombre, str) else bytes(nombre)
    return _hash251_nombre(datos) + 256 * len(datos)


def _tabla_base_winansi():
    """(clave, unicode) por codigo para WinAnsiEncoding (nombres AGL)."""
    out = [None] * 256
    agl = dict(_ftt_mod._NOMBRE_A_UNICODE)
    for c in range(32, 256):
        try:
            ch = bytes([c]).decode('cp1252')
            u = ord(ch) if len(ch) == 1 else None
        except Exception:
            u = None
        if c in _ft1_mod._WINANSI_A_NOMBRE:
            nombre = _ft1_mod._WINANSI_A_NOMBRE[c]
            uu = agl.get(nombre, u)
            out[c] = (_clave_nombre(nombre), int(uu if uu is not None else (u or c)))
    return out


def _tabla_base_standard():
    out = [None] * 256
    agl = dict(_ftt_mod._NOMBRE_A_UNICODE)
    for c, nombre in _ft1_mod._ASCII_A_NOMBRE.items():
        uu = agl.get(nombre, c)
        out[c] = (_clave_nombre(nombre), int(uu))
    return out


def _tabla_base_mac():
    out = [None] * 256
    for c, g in enumerate(_fe.ENCODINGS['MacRomanEncoding']):
        if g:
            nombre = _fe.GLIFOS[g - 1]
            out[c] = (_clave_nombre(nombre), ord(bytes([c]).decode('mac_roman')))
    return out


_TABLA_WINANSI = _tabla_base_winansi()
_TABLA_MAC = _tabla_base_mac()
_TABLA_STANDARD = _tabla_base_standard()


def _mapa_agl():
    """clave nombre AGL -> Unicode (subconjunto comun de ISO/AGL)."""
    m = {}
    for nombre, cp in _ftt_mod._NOMBRE_A_UNICODE.items():
        m[_clave_nombre(nombre)] = int(cp)
    for c, nombre in _ft1_mod._WINANSI_A_NOMBRE.items():
        try:
            ch = bytes([c]).decode('cp1252')
            cp = ord(ch) if len(ch) == 1 else c
        except Exception:
            cp = c
        m.setdefault(_clave_nombre(nombre), cp)
    for c in range(33, 127):
        m.setdefault(_clave_nombre(chr(c)), c)
    return m


_AGL_KEY_A_UNICODE = _mapa_agl()

# Tablas de las 14 fuentes estándar (ISO 32000-1 9.6.2.2) en la arena de
# paso 2, entre FR_BUF_LOG+FR_BUF_CAP y CAM_STATE_LOG (20_100_000).  El
# emisor las rellena con escrituras dinámicas canónicas (O(1) en bf2c y
# lentas en BF puro, como el resto de tablas indexadas).
FR_TAB_LOG = 20_030_000
FR_NG = _fe.N_GLIFOS                 # gids 0 (desconocido) .. 653
FR_NENC = len(_fe.ENCODINGS_PDF)     # 6 codificaciones base
FR_NF = 10                           # fuentes 4..13 (Courier es 600 fijo)
FR_ENC_TAB = FR_TAB_LOG
FR_WTAB_AFM = FR_ENC_TAB + FR_NENC * 256
FR_GID_ASCII = FR_WTAB_AFM + FR_NF * FR_NG
FR_NOMBRE_KEYS = FR_GID_ASCII + FR_NG
FR_NOMBRE_VALS = FR_NOMBRE_KEYS + _fe.TAM_NOMBRE
FR_UNI_TAB = FR_NOMBRE_VALS + _fe.TAM_NOMBRE
FR_UNI_LEN = len(_fe.UNI_TAB)
FR_TAB_TMP = FR_UNI_TAB + FR_UNI_LEN
FR_TAB_END = FR_TAB_TMP + 1
assert FR_TAB_END < 20_100_000
# Tamaño de tabla de nombres/uni: se comprueba en lector.py.

TIPO_NINGUNA = 0
TIPO_TYPE3 = 1
TIPO_TRUETYPE = 2
TIPO_TYPE1 = 3
TIPO_CFF = 4
TIPO_TYPE0 = 5

_CELDAS = (
    'FR_POS', 'FR_POS2', 'FR_FOUND', 'FR_FOUND2', 'FR_C',
    'FR_F1', 'FR_F2', 'FR_F3', 'FR_F4',
    'FR_OK', 'FR_OK2', 'FR_S', 'FR_M',
    'FR_TMP', 'FR_TMP2', 'FR_TMP3', 'FR_TMP4',
    'FR_ACC', 'FR_ACC2', 'FR_DIG', 'FR_CNT',
    'FR_FIRST', 'FR_LAST', 'FR_I', 'FR_J', 'FR_REM', 'FR_LOOP',
    'FR_IDX', 'FR_VAL', 'FR_W', 'FR_ZERO', 'FR_DW',
    'FR_OBJ', 'FR_DESC', 'FR_DESC2', 'FR_FF', 'FR_SUB',
    'FR_ST_POS', 'FR_ST_LEN', 'FR_ST_DATA', 'FR_ST_OK', 'FR_ST_FLT',
    'FR_ST_OFF', 'FR_ST_CAN', 'FR_ST_B', 'FR_ST_ACC', 'FR_UPM', 'FR_NT',
    'FR_OFF', 'FR_CMP', 'FR_B0', 'FR_B1', 'FR_B2', 'FR_B3',
    'FR_FLAG', 'FR_IT', 'FR_N', 'FR_SIG',
    'FR_ST_C', 'FR_ST_D', 'FR_SCR', 'FR_VALPOS', 'FR_KIND',
    # Fuentes estándar: hash doble de nombres, búsqueda de gid y hex uniXXXX.
    'FR_H1', 'FR_H2', 'FR_LEN', 'FR_KEY', 'FR_SLOT', 'FR_GID',
    'FR_CP', 'FR_CH', 'FR_NEW', 'FR_B', 'FR_ITER', 'FR_ENC_OBJ',
)

_ST_ESTATICAS = (
    'FR_ACTIVA', 'FR_TIPO', 'FR_CODE2', 'FR_HI_PEND', 'FR_HI_BYTE',
    'FR_NO_DRAW', 'FR_DW',
    'FR_X0_S', 'FR_X0_M', 'FR_Y0_S', 'FR_Y0_M',
    'FR_X1_S', 'FR_X1_M', 'FR_Y1_S', 'FR_Y1_M',
    # Estado de fuentes estándar / sustitución no embebida.
    'FR_STD', 'FR_ENC', 'FR_MISSING', 'FR_HASW', 'FR_WFIRST', 'FR_WLAST',
    'FR_ASCII', 'FR_CLAS',
)
_ST_EXTRA = ('FR_STD', 'FR_ENC', 'FR_MISSING', 'FR_HASW', 'FR_WFIRST',
             'FR_WLAST', 'FR_ASCII', 'FR_CLAS')


class FuentesRuntime:
    """Emisor BF para resolver fuentes PDF y calcular avances/bbox runtime."""

    def __init__(self, pars, st, base_celdas=None, contornos_cb=None):
        self.pars = pars
        self.b = pars.b
        self.c = pars.c
        self.st = st
        self.contornos_cb = contornos_cb
        if base_celdas is not None:
            # Celdas de trabajo en el hueco estatico (no consumen las 193
            # celdas libres del parser, que anotaciones necesita).
            for i, nombre in enumerate(_CELDAS):
                if nombre not in self.c:
                    addr = int(base_celdas) + i
                    assert addr < 20_000_000, (nombre, addr)
                    self.c[nombre] = addr
        else:
            for nombre in _CELDAS:
                if nombre not in self.c:
                    pars.nueva(nombre)
        for i, nombre in enumerate(_CELDAS_EXTRA):
            if nombre not in self.c:
                self.c[nombre] = FR_EXTRA_BASE + i
        # Estado estatico extra de fuentes estándar, contiguo a las celdas
        # de trabajo (el lector lo exporta para txn_cargar_glifo).
        for i, nombre in enumerate(_ST_EXTRA):
            if nombre not in self.st:
                if base_celdas is not None:
                    addr = int(base_celdas) + len(_CELDAS) + i
                    assert addr < 20_000_000, (nombre, addr)
                    self.st[nombre] = addr
                else:
                    self.st[nombre] = pars.nueva(nombre)
            # Tambien en pars.c para usar las macros del parser (menor,
            # celdas_iguales, copiar) sobre el estado estático extra.
            self.c[nombre] = self.st[nombre]
                # Runtime de codificacion de texto, CMaps y metricas CID.
        self.trt = texto_runtime.TextoRuntime(self)

    def _bcopy(self, a, b_addr):
        """dst += src (conserva src) con temporal cerca de la region activa."""
        b = self.b
        c = self.c
        # direcciones >= ARENA_LOG son celdas del parser (arena fisica cerca)
        if a >= 20000000 or b_addr >= 20000000:
            t = c['FR_SCR']
        else:
            t = SCRATCH
        b.clear(t)
        b.copy(a, b_addr, t)
        b.clear(t)

    # ------------------------------------------------------------------
    # basicos
    # ------------------------------------------------------------------
    def _st(self, nombre):
        return self.st[nombre]

    def _st_set(self, nombre, val):
        b = self.b
        d = self.st[nombre]
        b.clear(d)
        b.set(d, int(val))

    def _st_from(self, nombre, src):
        b = self.b
        d = self.st[nombre]
        b.clear(d)
        self._bcopy(src, d)

    def _st_to(self, dst, nombre):
        b = self.b
        s = self.st[nombre]
        b.clear(dst)
        self._bcopy(s, dst)

    def _copy(self, src_nombre, dst_nombre):
        b = self.b
        s, d = self.c[src_nombre], self.c[dst_nombre]
        b.clear(d)
        self._bcopy(s, d)

    def _no(self, a_nombre, out_nombre):
        """out = (a == 0) booleano; robusto con celdas estaticas (no depende
        de que los temporales T0/T1 del parser sigan a cero)."""
        b = self.b; c = self.c
        out = c[out_nombre]
        tmp = c['FR_CMP']
        b.clear(tmp); b.clear(out); b.set(out, 1)
        b.copy(c[a_nombre], tmp, SCRATCH)
        b.if_(tmp, lambda: b.clear(out))
        b.clear(tmp)

    def _setp(self, nombre, val):
        self.pars.poner(nombre, int(val))

    def _eq_addr(self, addr, k, out_nombre):
        b = self.b; c = self.c
        b.clear(c['FR_VAL'])
        self._bcopy(addr, c['FR_VAL'])
        self.pars.poner('FR_TMP', int(k))
        self.pars.celdas_iguales('FR_VAL', 'FR_TMP', out_nombre)

    def _st_eq(self, nombre, k, out_nombre):
        """out = (estatica == k).  Usa parser TMP/TMP2."""
        b = self.b
        self._st_to(self.c['FR_TMP'], nombre)
        self.pars.poner('FR_TMP2', int(k))
        self.pars.celdas_iguales('FR_TMP', 'FR_TMP2', out_nombre)
        b.clear(self.c['FR_TMP'])

    # ------------------------------------------------------------------
    # arithmetic helpers on parser cells
    # ------------------------------------------------------------------
    def _mul10(self, nombre):
        """nombre *= 10 (conserva; coste O(valor))."""
        b = self.b; c = self.c
        t = c['FR_TMP4']
        b.clear(t)
        self._bcopy(c[nombre], t)
        b.clear(c[nombre])
        for _ in range(10):
            self._bcopy(t, c[nombre])
        b.clear(t)

    def _dbl(self, nombre):
        b = self.b; c = self.c
        t = c['FR_TMP4']
        b.clear(t)
        self._bcopy(c[nombre], t)
        b.move(t, c[nombre])

    def _shr8(self, src_nombre, dst_nombre):
        """dst = src//256; conserva src."""
        b = self.b; c = self.c; a = self.trt._a
        for n in ('S_ANC', 'S_Q', 'S_REM', 'S_KC', 'S_FL', 'S_L', 'S_GE',
                  'S_1', 'S_2', 'S_3', 'S_4'):
            b.clear(a(n))
        indice.descomponer_pow2(
            b, anchor=a('S_ANC'), shift=8, val=c[src_nombre],
            q=a('S_Q'), rem=a('S_REM'), kcell=a('S_KC'), flag=a('S_FL'),
            less=a('S_L'), ge=a('S_GE'), t1=a('S_1'), t2=a('S_2'),
            t3=a('S_3'), t4=a('S_4'))
        b.clear(c[dst_nombre])
        b.move(a('S_Q'), c[dst_nombre])
        b.clear(a('S_REM'))

    # ------------------------------------------------------------------
    # lectura de streams de fuente
    # ------------------------------------------------------------------
    def _leer_stream_byte(self, off_nombre, out_nombre):
        """out = byte del stream activo en offset `off`; 0 si fuera."""
        pars = self.pars; b = self.b; c = self.c
        b.clear(c[out_nombre])
        # rama plano (FR_ST_FLT==0)
        def plano():
            pars.copiar('FR_ST_DATA', 'FR_ST_C')
            pars.sumar(off_nombre, 'FR_ST_C')
            pars.menor('FR_ST_C', 'LEN', 'FR_F1')
            def dentro():
                pars.leer_pdf('FR_ST_C', out_nombre)
            pars.si('FR_F1', dentro)
        # rama flate (FR_ST_FLT==1)
        def flate():
            pars.menor(off_nombre, 'FR_ST_LEN', 'FR_F1')
            def dentro():
                inflate.leer_dinamico(b, FR_BUF_LOG, c[off_nombre],
                                      c[out_nombre], c['FR_TMP'])
            pars.si('FR_F1', dentro)
        pars.poner('FR_FLAG', 0)
        self._no('FR_ST_FLT', 'FR_FLAG')
        pars.si('FR_FLAG', plano)
        pars.poner('FR_FLAG', 0)
        pars.copiar('FR_ST_FLT', 'FR_FLAG')
        pars.si('FR_FLAG', flate)
        b.clear(c['FR_FLAG']); b.clear(c['FR_F2'])

    def _leer_stream_u(self, off_nombre, nbytes, out_nombre):
        pars = self.pars; b = self.b; c = self.c
        b.clear(c[out_nombre])
        b.clear(c[out_nombre])
        for _ in range(int(nbytes)):
            self._leer_stream_byte(off_nombre, 'FR_ST_D')
            b.add(c[off_nombre], 1)
            # out = out*256 + byte
            self._dbl_256(out_nombre)
            self._bcopy(c['FR_ST_D'], c[out_nombre])
        b.clear(c['FR_ST_D'])

    def _dbl_256(self, nombre):
        b = self.b; c = self.c
        t = c['FR_TMP4']
        for _ in range(8):
            b.clear(t)
            self._bcopy(c[nombre], t)
            b.move(t, c[nombre])

    def _leer_stream_s16(self, off_nombre, s_nombre, m_nombre):
        pars = self.pars; b = self.b; c = self.c
        self._leer_stream_u(off_nombre, 2, 'FR_N')
        pars.poner('FR_TMP3', 32768)
        pars.menor('FR_N', 'FR_TMP3', 'FR_F1')  # 1 = positivo
        b.clear(c[s_nombre]); b.clear(c[m_nombre])
        def positivo():
            self._bcopy(c['FR_N'], c[m_nombre])
        def negativo():
            b.set(c[s_nombre], 1)
            b.set(c[m_nombre], 65536)
            b.clear(c['FR_ACC'])
            self._bcopy(c['FR_N'], c['FR_ACC'])
            def paso():
                b.sub(c[m_nombre], 1)
                b.sub(c['FR_ACC'], 1)
            b.while_(c['FR_ACC'], paso)
        pars.poner('FR_F2', 1)
        self._no('FR_F1', 'FR_F2')
        pars.si('FR_F1', positivo)
        pars.si('FR_F2', negativo)
        b.clear(c['FR_F1']); b.clear(c['FR_F2']); b.clear(c['FR_TMP3'])
        b.clear(c['FR_N'])

    def _abrir_fontfile(self, obj_nombre, inflar=True):
        """Localiza el stream y prepara FR_ST_* (plano o Flate simple).

        Con `inflar` un Flate queda descomprimido en FR_BUF; sin él, FR_ST_DATA
        y FR_ST_LEN son los del stream tal como está en el PDF.
        """
        pars = self.pars; b = self.b; c = self.c
        pars.poner('FR_ST_OK', 0); pars.poner('FR_ST_CAN', 0)
        pars.poner('FR_ST_FLT', 0); pars.poner('FR_ST_LEN', 0)
        pars.poner('FR_ST_DATA', 0)
        pars.quita_texto(obj_nombre)
        pars.scan_key(obj_nombre, b'stream', b'endobj', 'FR_ST_POS',
                      'FR_FOUND')
        def hay():
            pars.copiar('FR_ST_POS', 'FR_ST_DATA')
            pars.leer_pdf('FR_ST_DATA', 'FR_C')
            pars.igual('FR_C', 13, 'FR_F1')
            def cr():
                b.add(c['FR_ST_DATA'], 1)
                pars.leer_pdf('FR_ST_DATA', 'FR_C')
                pars.igual('FR_C', 10, 'FR_F2')
                def lf(): b.add(c['FR_ST_DATA'], 1)
                pars.si('FR_F2', lf)
            pars.si('FR_F1', cr)
            self._no('FR_F1', 'FR_F3')
            def no_cr():
                pars.igual('FR_C', 10, 'FR_F4')
                def lf(): b.add(c['FR_ST_DATA'], 1)
                pars.si('FR_F4', lf)
            pars.si('FR_F3', no_cr)
            pars.leer_longitud_clave(obj_nombre, 'FR_ST_LEN', 'FR_OK')
            def sin_len(): pars.poner('FR_ST_LEN', 1 << 24)
            pars.si_cero('FR_OK', sin_len)
            # /Filter
            pars.es_flate_simple(obj_nombre, 'FR_ST_FLT')
            pars.scan_key(obj_nombre, b'/Filter', b'stream', 'FR_POS',
                          'FR_FOUND')
            pars.poner('FR_F1', 0)  # 1 = filtro no soportado
            def con_filtro():
                pars.poner('FR_F2', 0)
                pars.igual('FR_ST_FLT', 0, 'FR_F3')
                def raro(): pars.poner('FR_F2', 1)
                pars.si('FR_F3', raro)
                pars.copiar('FR_F2', 'FR_F1')
            pars.si('FR_FOUND', con_filtro)
            # CAN = 1 si no hay filtro o es Flate simple
            pars.copiar('FR_F1', 'FR_ST_CAN')
            self._no('FR_F1', 'FR_ST_CAN')
            pars.poner('FR_ST_OK', 1)
            if not inflar:
                return
            # tope de longitud
            pars.poner('FR_TMP2', 400_000)
            pars.menor('FR_TMP2', 'FR_ST_LEN', 'FR_F3')
            def cap3(): pars.poner('FR_ST_LEN', 400_000)
            pars.si('FR_F3', cap3)
            # si Flate: descomprimir a FR_BUF_LOG
            pars.poner('FR_F2', 0)
            pars.igual('FR_ST_FLT', 1, 'FR_F3')
            def flate():
                pars.poner('FR_F2', 1)
                def clasico():
                    pars.copiar('FR_ST_LEN', 'FR_TMP2')
                def rango():
                    # La ventana BFRANG va alineada a bloque: el stream queda
                    # en PDF_BASE[RS_POS..RG_LEN) y la entrada se acota a eso.
                    pars._preparar_lectura_rango('FR_ST_DATA')
                    pars.copiar('RS_POS', 'FR_ST_DATA')
                    pars.copiar('FR_ST_LEN', 'FR_TMP2')
                    pars.copiar('RG_LEN', 'FR_TMP3')
                    pars.restar('FR_TMP3', 'RS_POS')
                    pars.menor('FR_TMP3', 'FR_TMP2', 'FR_F1')
                    def clamp():
                        pars.copiar('FR_TMP3', 'FR_TMP2')
                    pars.si('FR_F1', clamp)
                if pars.rango is None:
                    clasico()
                else:
                    pars._si_addr(pars.rango, rango)
                    pars._si_cero_addr(pars.rango, clasico)
                inflate.emitir_inflate(
                    b, self._a_pdf_base(), c['FR_TMP2'], FR_BUF_LOG,
                    c['FR_ST_LEN'], self._a_inflate_work(),
                    src_off=c['FR_ST_DATA'], src_resta=True,
                    limite_entrada=c['FR_TMP2'],
                    max_salida=FR_BUF_CAP)
            pars.si('FR_F3', flate)
        pars.si('FR_FOUND', hay)

    def _a_pdf_base(self):
        # direcciones absolutas de la arena tal cual las ve bfasm
        import pdfparse
        return pdfparse.PDF_BASE

    def _a_inflate_work(self):
        import pdfparse
        return pdfparse.INFLATE_WORK

    # ------------------------------------------------------------------
    # bbox y FontMatrix
    # ------------------------------------------------------------------
    def _init_bbox(self):
        b = self.b; st = self.st
        for nombre, v in (('FR_X0', 0), ('FR_Y0', 0),
                          ('FR_X1', 1000), ('FR_Y1', 1000)):
            b.clear(st[nombre + '_S'])
            b.clear(st[nombre + '_M'])
            b.set(st[nombre + '_M'], v * 256)

    def _leer_bbox_array(self, obj_nombre):
        """Lee /FontBBox [..] de obj (Q8.8 con signo) a las estaticas."""
        pars = self.pars; b = self.b; c = self.c; st = self.st
        pars.poner('FR_OK', 0)
        pars.scan_key_dict(obj_nombre, b'/FontBBox', 'FR_POS',
                      'FR_FOUND')
        def hay():
            pars.saltar_ws('FR_POS')
            pars.leer_pdf('FR_POS', 'FR_C')
            pars.igual('FR_C', 91, 'FR_F1')
            def arr():
                b.add(c['FR_POS'], 1)
                for nombre in ('FR_X0', 'FR_Y0', 'FR_X1', 'FR_Y1'):
                    pars.leer_num_fijo('FR_POS', 'FR_S', 'FR_M', 'FR_OK2')
                    b.clear(st[nombre + '_S'])
                    self._bcopy(c['FR_S'], st[nombre + '_S'])
                    b.clear(st[nombre + '_M'])
                    self._bcopy(c['FR_M'], st[nombre + '_M'])
                pars.poner('FR_OK', 1)
            pars.si('FR_F1', arr)
        pars.si('FR_FOUND', hay)

    def _leer_fontmatrix(self):
        """/FontMatrix como pares (signo, magnitud en 1/10^8)."""
        pars = self.pars; b = self.b; c = self.c
        fm = [('FR_FM_%sS' % x, 'FR_FM_%sM' % x) for x in 'ABCDEF']
        for sn, mn in fm:
            b.clear(c[sn]); b.clear(c[mn])
        b.set(c['FR_FM_AM'], 100000)
        b.set(c['FR_FM_DM'], 100000)
        pars.resolver_valor_clave('FR_OBJ', b'/FontMatrix', 'FR_POS',
                                  'FR_FOUND', None)
        def hay():
            pars.saltar_ws('FR_POS')
            pars.leer_pdf('FR_POS', 'FR_C')
            pars.igual('FR_C', 91, 'FR_F1')
            def arr():
                b.add(c['FR_POS'], 1)
                for sn, mn in fm:
                    pars.leer_num_fijo('FR_POS', 'FR_S', 'FR_M', 'FR_OK2')
                    b.clear(c[sn]); self._bcopy(c['FR_S'], c[sn])
                    b.clear(c[mn]); self._bcopy(c['MAT_V8'], c[mn])
            pars.si('FR_F1', arr)
        pars.si('FR_FOUND', hay)

    # ------------------------------------------------------------------
    # TTF head
    # ------------------------------------------------------------------
    def _leer_ttf_head(self):
        pars = self.pars; b = self.b; c = self.c; st = self.st
        pars.poner('FR_OK', 0)
        # solo si stream legible
        pars.copiar('FR_ST_CAN', 'FR_F1')
        def leer():
            # numTables = u16 en offset 4
            pars.poner('FR_OFF', 4)
            self._leer_stream_u('FR_OFF', 2, 'FR_NT')
            pars.poner('FR_REM', 0)
            pars.copiar('FR_NT', 'FR_REM')
            pars.poner('FR_OFF', 12)
            pars.poner('FR_FLAG', 0)   # encontrado head
            pars.poner('FR_OK', 0)
            def paso():
                b.sub(c['FR_REM'], 1)
                # si ya encontrado, no hacer nada
                pars.es_cero('FR_FLAG', 'FR_F1')
                def buscar():
                    pars.copiar('FR_OFF', 'FR_ST_OFF')
                    for fb in ('FR_B0', 'FR_B1', 'FR_B2', 'FR_B3'):
                        self._leer_stream_u('FR_ST_OFF', 1, fb)
                    pars.poner('FR_OK', 1)
                    for fb, v in zip(('FR_B0', 'FR_B1', 'FR_B2', 'FR_B3'),
                                     (0x68, 0x65, 0x61, 0x64)):
                        pars.igual(fb, v, 'FR_F2')
                        def quita(): pars.poner('FR_OK', 0)
                        pars.si_cero('FR_F2', quita)
                    def head():
                        # saltar checksum (4) y leer offset u32
                        b.add(c['FR_ST_OFF'], 4)
                        pars.copiar('FR_ST_OFF', 'FR_TMP3')
                        self._leer_stream_u('FR_TMP3', 4, 'FR_ST_OFF')
                        pars.poner('FR_FLAG', 1)
                    pars.si('FR_OK', head)
                pars.si('FR_F1', buscar)
                b.add(c['FR_OFF'], 16)
            b.while_(c['FR_REM'], paso)
            # si flag: leer head
            pars.poner('FR_OK', 0)
            def con_head():
                pars.copiar('FR_FLAG', 'FR_OK')
                # upm
                pars.copiar('FR_ST_OFF', 'FR_ST_B')
                b.add(c['FR_ST_B'], 18)
                self._leer_stream_u('FR_ST_B', 2, 'FR_UPM')
                pars.es_cero('FR_UPM', 'FR_F1')
                def upm0(): pars.poner('FR_UPM', 1000)
                pars.si('FR_F1', upm0)
                # 4 coords a partir de +36
                pars.copiar('FR_ST_OFF', 'FR_ST_B')
                b.add(c['FR_ST_B'], 36)
                for nombre in ('FR_X0', 'FR_Y0', 'FR_X1', 'FR_Y1'):
                    self._leer_stream_s16('FR_ST_B', 'FR_S', 'FR_M')
                    # mil = M*1000/UPM ; q88 = mil*256
                    pars.poner('FR_TMP2', 1000)
                    pars.celdas_iguales('FR_UPM', 'FR_TMP2', 'FR_F1')
                    b.clear(c['FR_ACC'])
                    def mismo():
                        self._bcopy(c['FR_M'], c['FR_ACC'])
                    def general():
                        # ACC = M * 1000 por sumas repetidas de M
                        b.clear(c['FR_CNT']); b.set(c['FR_CNT'], 1000)
                        def sumar():
                            b.sub(c['FR_CNT'], 1)
                            self._bcopy(c['FR_M'], c['FR_ACC'])
                        b.while_(c['FR_CNT'], sumar)
                        # dividir por UPM con restas (cociente = mil)
                        b.clear(c['FR_I'])
                        pars.poner('FR_TMP3', 1)
                        b.set(c['FR_LOOP'], 1)
                        def div():
                            b.clear(c['FR_LOOP'])
                            pars.menor('FR_ACC', 'FR_UPM', 'FR_F2')
                            pars.poner('FR_F3', 1)
                            self._no('FR_F2', 'FR_F3')
                            def resta():
                                # ACC -= UPM (conserva UPM)
                                b.clear(c['FR_TMP4'])
                                self._bcopy(c['FR_UPM'], c['FR_TMP4'])
                                def rr():
                                    b.sub(c['FR_ACC'], 1)
                                    b.sub(c['FR_TMP4'], 1)
                                b.while_(c['FR_TMP4'], rr)
                                b.add(c['FR_I'], 1)
                                b.set(c['FR_LOOP'], 1)
                            pars.si('FR_F3', resta)
                        b.while_(c['FR_LOOP'], div)
                        b.clear(c['FR_ACC'])
                        self._bcopy(c['FR_I'], c['FR_ACC'])
                        b.clear(c['FR_I']); b.clear(c['FR_CNT'])
                    pars.si('FR_F1', mismo)
                    pars.poner('FR_F4', 1)
                    self._no('FR_F1', 'FR_F4')
                    pars.si('FR_F4', general)
                    # *256
                    b.clear(st[nombre + '_S'])
                    self._bcopy(c['FR_S'], st[nombre + '_S'])
                    b.clear(st[nombre + '_M'])
                    self._bcopy(c['FR_ACC'], st[nombre + '_M'])
                    for _k in range(8):
                        b.clear(c['FR_TMP4'])
                        self._bcopy(st[nombre + '_M'], c['FR_TMP4'])
                        b.move(c['FR_TMP4'], st[nombre + '_M'])
            pars.si('FR_FLAG', con_head)
        pars.si('FR_F1', leer)

    # ------------------------------------------------------------------
    # anchos
    # ------------------------------------------------------------------
    def _limpiar_tabla(self):
        b = self.b; c = self.c
        b.clear(c['FR_ZERO'])
        b.clear(c['FR_I'])
        b.clear(c['FR_REM']); b.set(c['FR_REM'], 256)
        def paso():
            inflate.escribir_dinamico(b, FR_WTAB_LOG, c['FR_I'],
                                      c['FR_ZERO'], c['FR_TMP'])
            b.add(c['FR_I'], 1)
            b.sub(c['FR_REM'], 1)
        b.while_(c['FR_REM'], paso)
        b.clear(c['FR_I']); b.clear(c['FR_REM'])

    def _leer_widths(self, obj_nombre, fino=False):
        """/Widths a la tabla de anchos: enteros, o en 1/10^8 si `fino`."""
        pars = self.pars; b = self.b; c = self.c
        self._st_set('FR_HASW', 0)
        self._st_set('FR_WFIRST', 0)
        self._st_set('FR_WLAST', 0)
        if self.contornos_cb is not None:
            import fuentes_contornos_runtime as fcr
            fcr.olvida_anchos(b)
        pars.poner('FR_FIRST', 0)
        pars.scan_key_dict(obj_nombre, b'/FirstChar', 'FR_POS',
                      'FR_FOUND')
        def si_first():
            pars.saltar_ws('FR_POS')
            pars.leer_entero('FR_POS', 'FR_FIRST', 'FR_OK')
        pars.si('FR_FOUND', si_first)
        pars.resolver_valor_clave(obj_nombre, b'/Widths', 'FR_POS',
                                  'FR_FOUND', None)
        def hay():
            pars.saltar_ws('FR_POS')
            pars.leer_pdf('FR_POS', 'FR_C')
            pars.igual('FR_C', 91, 'FR_F1')
            def arr():
                b.add(c['FR_POS'], 1)
                self._st_set('FR_HASW', 1)
                b.clear(c['FR_J'])
                pars.poner('FR_LOOP', 1)
                def paso():
                    pars.poner('FR_LOOP', 0)
                    pars.saltar_ws('FR_POS')
                    pars.menor('FR_POS', 'LEN', 'FR_F2')
                    def lee():
                        pars.leer_pdf('FR_POS', 'FR_C')
                        pars.igual('FR_C', 93, 'FR_F3')   # ']'
                        pars.poner('FR_F4', 0)
                        self._no('FR_F3', 'FR_F4')
                        def numero():
                            pars._asegurar_celdas('RL_INI', 'RL_SIG')
                            pars.copiar('FR_POS', 'RL_INI')
                            pars.leer_num_fijo('FR_POS', 'FR_S', 'FR_M',
                                               'FR_OK')
                            pars.ref_en_lista('RL_INI', 'FR_POS', 'RL_SIG')
                            def de_ref():
                                pars.leer_num_fijo('RL_INI', 'FR_S', 'FR_M',
                                                   'FR_OK')
                                pars.copiar('RL_SIG', 'FR_POS')
                            pars.si('RL_SIG', de_ref)
                            def ok():
                                if fino:
                                    pars.copiar('MAT_V8', 'FR_W')
                                else:
                                    self._shr8('FR_M', 'FR_W')
                                b.clear(c['FR_IDX'])
                                self._bcopy(c['FR_FIRST'], c['FR_IDX'])
                                self._bcopy(c['FR_J'], c['FR_IDX'])
                                b.clear(c['FR_I'])
                                self._bcopy(c['FR_IDX'], c['FR_I'])
                                inflate.escribir_dinamico(
                                    b, FR_WTAB_LOG, c['FR_I'],
                                    c['FR_W'], c['FR_TMP'])
                                if self.contornos_cb is not None:
                                    # y con sus decimales
                                    fcr.guarda_ancho_v8(b, c['FR_IDX'],
                                                        c['MAT_V8'])
                                b.add(c['FR_J'], 1)
                                pars.poner('FR_TMP', 256)
                                pars.menor('FR_J', 'FR_TMP', 'FR_F1')
                                def sigue(): pars.poner('FR_LOOP', 1)
                                pars.si('FR_F1', sigue)
                            pars.si('FR_OK', ok)
                            pars.poner('FR_TMP3', 0)
                            self._no('FR_OK', 'FR_TMP3')
                            def mal(): pars.poner('FR_LOOP', 0)
                            pars.si('FR_TMP3', mal)
                        pars.si('FR_F4', numero)
                    def fuera():
                        pars.poner('FR_LOOP', 0)
                    pars.poner('FR_TMP3', 0)
                    self._no('FR_F2', 'FR_TMP3')
                    pars.si('FR_F2', lee)
                    pars.si('FR_TMP3', fuera)
                b.while_(c['FR_LOOP'], paso)
                b.clear(c['FR_LOOP'])
                # Rango [FirstChar, FirstChar + J - 1] para MissingWidth.
                pars.es_cero('FR_J', 'FR_F1')
                def vacio():
                    self._st_set('FR_WFIRST', 1)
                    self._st_set('FR_WLAST', 0)
                pars.si('FR_F1', vacio)
                def lleno():
                    self._st_from('FR_WFIRST', c['FR_FIRST'])
                    b.clear(c['FR_N'])
                    self._bcopy(c['FR_FIRST'], c['FR_N'])
                    self._bcopy(c['FR_J'], c['FR_N'])
                    b.sub(c['FR_N'], 1)
                    self._st_from('FR_WLAST', c['FR_N'])
                pars.si_cero('FR_F1', lleno)
                b.clear(c['FR_N']); b.clear(c['FR_F1'])
            pars.si('FR_F1', arr)
        pars.si('FR_FOUND', hay)

    def _leer_dw(self, obj_nombre):
        pars = self.pars
        pars.poner('FR_DW', 1000)
        pars.resolver_valor_clave(obj_nombre, b'/DW', 'FR_POS', 'FR_FOUND',
                                  None)
        def hay():
            pars.saltar_ws('FR_POS')
            pars.leer_entero('FR_POS', 'FR_DW', 'FR_OK')
        pars.si('FR_FOUND', hay)

    def _leer_w_cid(self, obj_nombre):
        """Lee /W (formas `c [w...]` y `c1 c2 w`) a la tabla de 256 anchos.

        Solo se cachean CID < 256; el resto usa /DW como respaldo (limite
        documentado para Identity-H de subconjuntos pequenos).
        """
        pars = self.pars; b = self.b; c = self.c
        pars.scan_key_dict(obj_nombre, b'/W', 'FR_POS', 'FR_FOUND')

        def hay():
            pars.saltar_ws('FR_POS')
            pars.menor('FR_POS', 'LEN', 'FR_F1')

            def dentro():
                pars.leer_pdf('FR_POS', 'FR_C')
                pars.igual('FR_C', 91, 'FR_F1')

                def arr():
                    b.add(c['FR_POS'], 1)
                    b.clear(c['FR_ENC_LOOP'])
                    b.set(c['FR_ENC_LOOP'], 2048)

                    def vuelta():
                        b.sub(c['FR_ENC_LOOP'], 1)
                        pars.saltar_ws('FR_POS')
                        pars.menor('FR_POS', 'LEN', 'FR_F2')
                        def dentro():
                            pars.leer_pdf('FR_POS', 'FR_C')
                            pars.igual('FR_C', 93, 'FR_F3')
                            def cierra():
                                b.clear(c['FR_ENC_LOOP'])
                            pars.si('FR_F3', cierra)
                            pars.es_cero('FR_F3', 'FR_F4')
                            def sigue():
                                pars.saltar_ws('FR_POS')
                                pars.leer_pdf('FR_POS', 'FR_C')
                                pars.es_digito('FR_C', 'FR_F4')
                                def es_num():
                                    pars.leer_entero('FR_POS', 'FR_FIRST',
                                                     'FR_ENC_OK')
                                    pars.saltar_ws('FR_POS')
                                    pars.leer_pdf('FR_POS', 'FR_C')
                                    pars.igual('FR_C', 91, 'FR_F3')
                                    def es_lista():
                                        b.add(c['FR_POS'], 1)
                                        b.clear(c['FR_I'])
                                        b.copy(c['FR_FIRST'], c['FR_I'], SCRATCH)
                                        b.clear(c['FR_ENC_TMP2'])
                                        b.set(c['FR_ENC_TMP2'], 1)
                                        def lee_lista():
                                            b.clear(c['FR_ENC_TMP2'])
                                            pars.saltar_ws('FR_POS')
                                            pars.menor('FR_POS', 'LEN', 'FR_F3')
                                            def ll_dentro():
                                                pars.leer_pdf('FR_POS', 'FR_C')
                                                pars.igual('FR_C', 93, 'FR_F3')
                                                pars.es_cero('FR_F3', 'FR_F4')
                                                def num():
                                                    pars.leer_entero('FR_POS',
                                                        'FR_W', 'FR_ENC_OK')
                                                    pars.menor('FR_I', 'C256',
                                                               'FR_ENC_OK')
                                                    def pon():
                                                        b.clear(c['FR_ENC_TMP'])
                                                        b.copy(c['FR_I'],
                                                               c['FR_ENC_TMP'], SCRATCH)
                                                        b.clear(c['FR_ENC_TMP3'])
                                                        inflate.escribir_dinamico(
                                                            b, FR_WTAB_LOG,
                                                            c['FR_ENC_TMP'],
                                                            c['FR_W'],
                                                            c['FR_ENC_TMP3'])
                                                    pars.si('FR_ENC_OK', pon)
                                                    b.add(c['FR_I'], 1)
                                                    b.set(c['FR_ENC_TMP2'], 1)
                                                pars.si('FR_F4', num)
                                            pars.si('FR_F3', ll_dentro) if False else None
                                            def ll_dentro2():
                                                pass
                                            pars.si('FR_F3', ll_dentro)
                                            # continuar mientras tmp2
                                            def rep():
                                                b.clear(c['FR_ENC_TMP2'])
                                                pars.saltar_ws('FR_POS')
                                                pars.menor('FR_POS', 'LEN', 'FR_F3')
                                                def dentro2():
                                                    pars.leer_pdf('FR_POS', 'FR_C')
                                                    pars.igual('FR_C', 93, 'FR_F3')
                                                    pars.es_cero('FR_F3', 'FR_F4')
                                                    def num():
                                                        pars.leer_entero('FR_POS',
                                                            'FR_W', 'FR_ENC_OK')
                                                        pars.menor('FR_I', 'C256',
                                                                   'FR_ENC_OK')
                                                        def pon():
                                                            b.clear(c['FR_ENC_TMP'])
                                                            b.copy(c['FR_I'],
                                                                   c['FR_ENC_TMP'], SCRATCH)
                                                            b.clear(c['FR_ENC_TMP3'])
                                                            inflate.escribir_dinamico(
                                                                b, FR_WTAB_LOG,
                                                                c['FR_ENC_TMP'],
                                                                c['FR_W'],
                                                                c['FR_ENC_TMP3'])
                                                        pars.si('FR_ENC_OK', pon)
                                                        b.add(c['FR_I'], 1)
                                                        b.set(c['FR_ENC_TMP2'], 1)
                                                    pars.si('FR_F4', num)
                                                pars.si('FR_F3', dentro2)
                                            # bucle real usando FR_ENC_TMP2
                                            def bucle_lista():
                                                # ya en bucle; usar while sobre tmp2? se
                                                # consume al principio del cuerpo, asi que
                                                #转子 con una bandera distinta: rehacer simple
                                                pass
                                        # implementacion iterativa con while en FR_ENC_TMP2
                                        # (celda consumida al entrar cada vuelta)
                                        b.clear(c['FR_ENC_TMP2'])
                                        b.set(c['FR_ENC_TMP2'], 1)
                                        def paso_l():
                                            b.clear(c['FR_ENC_TMP2'])
                                            pars.saltar_ws('FR_POS')
                                            pars.menor('FR_POS', 'LEN', 'FR_F3')
                                            def ll_dentro3():
                                                pars.leer_pdf('FR_POS', 'FR_C')
                                                pars.igual('FR_C', 93, 'FR_F3')
                                                pars.es_cero('FR_F3', 'FR_F4')
                                                def num3():
                                                    pars.leer_entero('FR_POS',
                                                        'FR_W', 'FR_ENC_OK')
                                                    pars.menor('FR_I', 'C256',
                                                               'FR_ENC_OK')
                                                    def pon3():
                                                        b.clear(c['FR_ENC_TMP'])
                                                        b.copy(c['FR_I'],
                                                               c['FR_ENC_TMP'], SCRATCH)
                                                        b.clear(c['FR_ENC_TMP3'])
                                                        inflate.escribir_dinamico(
                                                            b, FR_WTAB_LOG,
                                                            c['FR_ENC_TMP'],
                                                            c['FR_W'],
                                                            c['FR_ENC_TMP3'])
                                                    pars.si('FR_ENC_OK', pon3)
                                                    b.add(c['FR_I'], 1)
                                                    b.set(c['FR_ENC_TMP2'], 1)
                                                pars.si('FR_F4', num3)
                                            pars.si('FR_F3', ll_dentro3)
                                        b.while_(c['FR_ENC_TMP2'], paso_l)
                                    pars.si('FR_F3', es_lista)
                                    pars.es_cero('FR_F3', 'FR_F4')
                                    def es_rango():
                                        # c1 c2 w
                                        pars.saltar_ws('FR_POS')
                                        pars.leer_entero('FR_POS', 'FR_LAST',
                                                         'FR_ENC_OK')
                                        pars.saltar_ws('FR_POS')
                                        pars.leer_entero('FR_POS', 'FR_W',
                                                         'FR_ENC_OK')
                                        b.clear(c['FR_I'])
                                        b.copy(c['FR_FIRST'], c['FR_I'], SCRATCH)
                                        b.clear(c['FR_ENC_TMP2'])
                                        b.set(c['FR_ENC_TMP2'], 1)
                                        def paso_r():
                                            b.clear(c['FR_ENC_TMP2'])
                                            pars.menor('FR_I', 'C256', 'FR_ENC_OK')
                                            def pon():
                                                b.clear(c['FR_ENC_TMP'])
                                                b.copy(c['FR_I'], c['FR_ENC_TMP'], SCRATCH)
                                                b.clear(c['FR_ENC_TMP3'])
                                                inflate.escribir_dinamico(
                                                    b, FR_WTAB_LOG,
                                                    c['FR_ENC_TMP'], c['FR_W'],
                                                    c['FR_ENC_TMP3'])
                                            pars.si('FR_ENC_OK', pon)
                                            # continuar si c1 <= c2 y c1<256
                                            pars.menor('FR_LAST', 'FR_I', 'FR_F1')
                                            pars.es_cero('FR_F1', 'FR_F2')
                                            pars.menor('FR_I', 'C256', 'FR_F3')
                                            def sigue_r():
                                                b.add(c['FR_I'], 1)
                                                b.set(c['FR_ENC_TMP2'], 1)
                                            pars.si('FR_F2', sigue_r)
                                        b.while_(c['FR_ENC_TMP2'], paso_r)
                                    pars.si('FR_F4', es_rango)
                                pars.si('FR_F4', es_num)
                                pars.es_cero('FR_F4', 'FR_F1')
                                def salta():
                                    b.add(c['FR_POS'], 1)
                                pars.si('FR_F1', salta)
                            pars.si('FR_F4', sigue)
                        pars.si('FR_F2', dentro)
                    b.while_(c['FR_ENC_LOOP'], vuelta)
                pars.si('FR_F1', arr)
            pars.si('FR_F1', dentro)
        pars.si('FR_FOUND', hay)

    # ------------------------------------------------------------------
    # seleccion en Tf
    # ------------------------------------------------------------------
    def _recursos_del_padre(self):
        """FR_OBJ = los /Resources que tapan los de la página: hay ficheros con
        la fuente solo en ellos"""
        pars = self.pars
        pars.poner('FR_FOUND', 0)
        pars.scan_key_dict('PAGEOFF', b'/Parent', 'FR_POS', 'FR_FOUND')
        pars.poner('FR_OBJ', 0)

        def padre():
            self._resolver_ref('FR_POS', 'FR_POS2')

            def sube():
                pars._buscar_heredado('FR_POS2', b'/Resources', 'FR_POS',
                                      'FR_FOUND')
                pars.si('FR_FOUND', lambda: self._resolver_ref(
                    'FR_POS', 'FR_OBJ'))
            pars.si('FR_OK', sube)
        pars.si('FR_FOUND', padre)

    def _localizar_fuente(self, out_obj_nombre, del_padre=False):
        """Busca /Font /Nombre en los recursos activos (F_CUR_RES) y deja
        en out_obj_nombre el offset del objeto fuente; RT_OK=1 si lo halla.
        Secuencial (scan_key + buscar_nombre_en_dict + parse/seq), sin
        buscar_off inline."""
        pars = self.pars; b = self.b; c = self.c
        pars.poner('RT_OK', 0)
        b.clear(c[out_obj_nombre])
        if del_padre:
            self._recursos_del_padre()
        else:
            self._st_to(c['FR_OBJ'], 'F_CUR_RES')
        pars.scan_key('FR_OBJ', b'/Font', b'endobj', 'FR_POS', 'FR_FOUND')
        def hay_font():
            pars.saltar_ws('FR_POS')
            pars.leer_pdf('FR_POS', 'FR_C')
            pars.igual('FR_C', 60, 'FR_F1')   # '<' (dict inline)
            def inline():
                pars.copiar('FR_POS', 'FR_POS2')
                pars.buscar_nombre_en_dict('FR_POS2', 'FR_VALPOS', 'FR_KIND',
                                           'FR_OK')
                def enc():
                    pars.saltar_ws('FR_VALPOS')
                    self._resolver_ref('FR_VALPOS', out_obj_nombre)
                    def ok():
                        b.set(c['RT_OK'], 1)
                        b.set(c['RT_KIND'], 0)
                    pars.si('FR_OK', ok)
                pars.si('FR_OK', enc)
            pars.si('FR_F1', inline)
            pars.poner('FR_F2', 1)
            self._no('FR_F1', 'FR_F2')
            def ref():
                self._resolver_ref('FR_POS', 'FR_OBJ')
                def obj_ok():
                    pars.buscar_nombre_en_dict('FR_OBJ', 'FR_VALPOS',
                                               'FR_KIND', 'FR_OK')
                    def enc():
                        pars.saltar_ws('FR_VALPOS')
                        self._resolver_ref('FR_VALPOS', out_obj_nombre)
                        def ok():
                            b.set(c['RT_OK'], 1)
                            b.set(c['RT_KIND'], 0)
                        pars.si('FR_OK', ok)
                    pars.si('FR_OK', enc)
                pars.si('FR_OK', obj_ok)
            pars.si('FR_F2', ref)
        pars.si('FR_FOUND', hay_font)
        b.clear(c['FR_FLAG'])

    # ------------------------------------------------------------------
    # Codificacion simple (WinAnsi/Standard/Differences) runtime
    # ------------------------------------------------------------------
    def _enc_limpiar(self):
        pars = self.pars; b = self.b; c = self.c
        b.clear(c['FR_ENC_TMP2'])
        b.clear(c['FR_ENC_TMP3'])
        b.clear(c['FR_ENC_CODE'])
        b.clear(c['FR_ENC_LOOP']); b.set(c['FR_ENC_LOOP'], 256)

        def paso():
            b.clear(c['FR_ENC_TMP'])
            b.copy(c['FR_ENC_CODE'], c['FR_ENC_TMP'], SCRATCH)
            b.clear(c['FR_ENC_TMP3'])
            inflate.escribir_dinamico(b, FR_ENC_KEY_LOG, c['FR_ENC_TMP'],
                                      c['FR_ENC_TMP2'], c['FR_ENC_TMP3'])
            inflate.escribir_dinamico(b, FR_ENC_UC_LOG, c['FR_ENC_TMP'],
                                      c['FR_ENC_TMP2'], c['FR_ENC_TMP3'])
            b.add(c['FR_ENC_CODE'], 1)
            b.sub(c['FR_ENC_LOOP'], 1)

        b.while_(c['FR_ENC_LOOP'], paso)
        b.clear(c['FR_ENC_CODE'])

    def _igual_k(self, nombre, val, out='FR_ENC_OK'):
        b = self.b; c = self.c
        b.clear(c['FR_EXT_T0'])
        b.set(c['FR_EXT_T0'], int(val))
        self.pars.celdas_iguales(nombre, 'FR_EXT_T0', out)

    def _enc_poner_tabla(self, code_cell, key_cell, uc_cell):
        b = self.b; c = self.c
        b.clear(c['FR_ENC_TMP'])
        b.copy(code_cell, c['FR_ENC_TMP'], SCRATCH)
        b.clear(c['FR_ENC_TMP3'])
        inflate.escribir_dinamico(b, FR_ENC_KEY_LOG, c['FR_ENC_TMP'],
                                  key_cell, c['FR_ENC_TMP3'])
        inflate.escribir_dinamico(b, FR_ENC_UC_LOG, c['FR_ENC_TMP'],
                                  uc_cell, c['FR_ENC_TMP3'])

    def _ff_claves(self, k=None):
        """Claves de los nombres de la codificación k (0 Standard, 1 WinAnsi,
        2 MacRoman); sin k, ninguna: manda la codificación de la fuente."""
        b = self.b; c = self.c
        b.clear(c['FR_ENC_CODE'])
        b.clear(c['FR_ENC_LOOP']); b.set(c['FR_ENC_LOOP'], 256)
        b.clear(c['FR_ENC_KEY'])

        def paso():
            if k is not None:
                inflate.leer_dinamico(b, FF_BASE_LOG + 256 * k,
                                      c['FR_ENC_CODE'], c['FR_ENC_KEY'],
                                      c['FR_ENC_TMP3'])
            inflate.escribir_dinamico(b, FF_CLAVE_LOG, c['FR_ENC_CODE'],
                                      c['FR_ENC_KEY'], c['FR_ENC_TMP3'])
            b.clear(c['FR_ENC_KEY'])
            inflate.escribir_dinamico(b, FF_GNUM_LOG, c['FR_ENC_CODE'],
                                      c['FR_ENC_KEY'], c['FR_ENC_TMP3'])
            b.add(c['FR_ENC_CODE'], 1)
            b.sub(c['FR_ENC_LOOP'], 1)
        b.while_(c['FR_ENC_LOOP'], paso)
        for n in ('FR_ENC_CODE', 'FR_ENC_KEY', 'FR_ENC_TMP3'):
            b.clear(c[n])

    def _ff_clave_diferencia(self):
        """Clave del nombre de /Differences que empieza en FR_POS2."""
        b = self.b; c = self.c; pars = self.pars
        b.clear(c['FR_KEY'])
        pars.leer_pdf('FR_POS2', 'FR_C')
        pars.igual('FR_C', 103, 'FR_F1')

        def numero():
            # /gN
            pars.copiar('FR_POS2', 'FR_LEN')
            b.add(c['FR_LEN'], 1)
            pars.leer_pdf('FR_LEN', 'FR_C')
            pars.es_digito('FR_C', 'FR_F2')

            def lee():
                pars.leer_entero('FR_LEN', 'FR_KEY', 'FR_OK')
                b.add(c['FR_KEY'], 1)
            pars.si('FR_F2', lee)
        pars.si('FR_F1', numero)
        b.clear(c['FR_ENC_TMP3'])
        inflate.escribir_dinamico(b, FF_GNUM_LOG, c['FR_ENC_CODE'],
                                  c['FR_KEY'], c['FR_ENC_TMP3'])
        self._consumir_nombre_doble('FR_POS2', 'FR_LEN', 'FR_H1', 'FR_H2',
                                    'FR_OK')
        self._clave_desde_hash('FR_KEY', 'FR_H1', 'FR_H2', 'FR_LEN')
        b.clear(c['FR_ENC_TMP3'])
        inflate.escribir_dinamico(b, FF_CLAVE_LOG, c['FR_ENC_CODE'],
                                  c['FR_KEY'], c['FR_ENC_TMP3'])
        for n in ('FR_POS2', 'FR_LEN', 'FR_H1', 'FR_H2', 'FR_OK', 'FR_KEY'):
            b.clear(c[n])

    def _enc_base(self, k, explicita=True):
        """Tabla de partida: 0 Standard, 1 WinAnsi, 2 MacRoman."""
        b = self.b; c = self.c
        self._enc_limpiar()
        self._ff_claves(k if explicita else None)
        tabla = (_TABLA_STANDARD, _TABLA_WINANSI, _TABLA_MAC)[k]
        for cod, par in enumerate(tabla):
            if par is None:
                continue
            key, uc = par
            b.clear(c['FR_ENC_CODE']); b.set(c['FR_ENC_CODE'], cod)
            b.clear(c['FR_ENC_KEY']); b.set(c['FR_ENC_KEY'], key)
            b.clear(c['FR_ENC_UC']); b.set(c['FR_ENC_UC'], uc)
            self._enc_poner_tabla(c['FR_ENC_CODE'], c['FR_ENC_KEY'],
                                  c['FR_ENC_UC'])

    def _enc_es_palabra(self, pos_nombre, palabra):
        """Compara el nombre en pos (sin '/') con `palabra`; restaura pos si
        no coincide. Devuelve el nombre de la celda de condicion (FR_ENC_OK)."""
        pars = self.pars; b = self.b; c = self.c
        b.clear(c['FR_ENC_POS2'])
        b.copy(c[pos_nombre], c['FR_ENC_POS2'], SCRATCH)
        pars.consumir_palabra(pos_nombre, palabra, 'FR_ENC_OK')
        pars.es_cero('FR_ENC_OK', 'FR_F1')

        def restaura():
            b.clear(c[pos_nombre])
            b.copy(c['FR_ENC_POS2'], c[pos_nombre], SCRATCH)

        pars.si('FR_F1', restaura)
        return 'FR_ENC_OK'

    def _enc_parsear(self):
        """Inicializa la tabla codigo->(nombre,Unicode) y aplica /Encoding."""
        pars = self.pars; b = self.b; c = self.c
        for n in ('FR_ENC_POS', 'FR_ENC_FOUND', 'FR_ENC_POS2', 'FR_ENC_OK',
                  'FR_ENC_CODE', 'FR_ENC_NAME_L', 'FR_ENC_NAME_H',
                  'FR_ENC_TMP', 'FR_ENC_TMP2', 'FR_ENC_TMP3', 'FR_ENC_LOOP',
                  'FR_ENC_UC', 'FR_ENC_KEY'):
            b.clear(c[n])
        self._enc_base(0, explicita=False)  # StandardEncoding por defecto
        pars.scan_key_dict('FR_OBJ', b'/Encoding', 'FR_ENC_POS',
                      'FR_ENC_FOUND')

        def hay():
            pars.saltar_ws('FR_ENC_POS')
            pars.menor('FR_ENC_POS', 'LEN', 'FR_F1')

            def dentro():
                pars.leer_pdf('FR_ENC_POS', 'FR_C')
                pars.igual('FR_C', 47, 'FR_F1')

                def nombre():
                    b.add(c['FR_ENC_POS'], 1)
                    ok = self._enc_es_palabra('FR_ENC_POS', b'WinAnsiEncoding')

                    def es_win():
                        self._enc_base(1)
                    pars.si(ok, es_win)
                    ok2 = self._enc_es_palabra('FR_ENC_POS', b'MacRomanEncoding')

                    def es_mac():
                        self._enc_base(2)
                    pars.si(ok2, es_mac)
                    ok3 = self._enc_es_palabra('FR_ENC_POS', b'StandardEncoding')

                    def es_std():
                        self._enc_base(0)
                    pars.si(ok3, es_std)

                pars.si('FR_F1', nombre)
                pars.es_cero('FR_F1', 'FR_F2')

                def dict_o_ref():
                    # valor en FR_ENC_POS: << ... >> o N 0 R
                    pars.leer_pdf('FR_ENC_POS', 'FR_C')
                    pars.igual('FR_C', 60, 'FR_F3')

                    def inline():
                        b.clear(c['FR_T3_OBJ'])
                        b.copy(c['FR_ENC_POS'], c['FR_T3_OBJ'], SCRATCH)

                    pars.si('FR_F3', inline)
                    pars.es_cero('FR_F3', 'FR_F4')

                    def ref():
                        b.clear(c['FR_T3_TMP'])
                        b.copy(c['FR_ENC_POS'], c['FR_T3_TMP'], SCRATCH)
                        self._resolver_ref('FR_T3_TMP', 'FR_T3_OBJ')

                    pars.si('FR_F4', ref)
                    # BaseEncoding dentro del diccionario
                    pars.scan_key_dict('FR_T3_OBJ', b'/BaseEncoding',
                                  'FR_T3_POS', 'FR_T3_FOUND')

                    def con_base():
                        pars.saltar_ws('FR_T3_POS')
                        pars.menor('FR_T3_POS', 'LEN', 'FR_F1')
                        def bdentro():
                            pars.leer_pdf('FR_T3_POS', 'FR_C')
                            pars.igual('FR_C', 47, 'FR_F1')
                            def bnom():
                                b.add(c['FR_T3_POS'], 1)
                                o1 = self._enc_es_palabra('FR_T3_POS',
                                                          b'WinAnsiEncoding')
                                def w(): self._enc_base(1)
                                pars.si(o1, w)
                                o3 = self._enc_es_palabra('FR_T3_POS',
                                                          b'MacRomanEncoding')
                                def m(): self._enc_base(2)
                                pars.si(o3, m)
                                o2 = self._enc_es_palabra('FR_T3_POS',
                                                          b'StandardEncoding')
                                def s(): self._enc_base(0)
                                pars.si(o2, s)
                            pars.si('FR_F1', bnom)
                        pars.si('FR_F1', bdentro)
                    pars.si('FR_T3_FOUND', con_base)
                    # Differences [codigo /nombre ...]
                    pars.scan_key_dict('FR_T3_OBJ', b'/Differences',
                                  'FR_T3_POS', 'FR_T3_FOUND')
                    def con_dif():
                        pars.saltar_ws('FR_T3_POS')
                        pars.leer_pdf('FR_T3_POS', 'FR_C')
                        pars.igual('FR_C', 91, 'FR_F1')
                        def arr():
                            b.add(c['FR_T3_POS'], 1)
                            b.clear(c['FR_ENC_CODE'])
                            b.clear(c['FR_ENC_LOOP'])
                            b.set(c['FR_ENC_LOOP'], 1024)
                            # bloque while con condicion compuesta:
                            # while loop>0: procesar un token
                            def vuelta():
                                b.sub(c['FR_ENC_LOOP'], 1)
                                pars.saltar_ws('FR_T3_POS')
                                pars.menor('FR_T3_POS', 'LEN', 'FR_F1')
                                def dentro():
                                    pars.leer_pdf('FR_T3_POS', 'FR_C')
                                    pars.igual('FR_C', 93, 'FR_F2')
                                    def cierra():
                                        b.clear(c['FR_ENC_LOOP'])
                                    pars.si('FR_F2', cierra)
                                    pars.es_cero('FR_F2', 'FR_F3')
                                    def sigue():
                                        pars.leer_pdf('FR_T3_POS', 'FR_C')
                                        pars.igual('FR_C', 47, 'FR_F3')
                                        def es_nombre():
                                            b.add(c['FR_T3_POS'], 1)
                                            pars.copiar('FR_T3_POS', 'FR_POS2')
                                            pars.consumir_nombre_mod251(
                                                'FR_T3_POS', 'FR_ENC_NAME_L',
                                                'FR_ENC_NAME_H', 'FR_ENC_OK')
                                            def ok():
                                                # clave = hash + 256*len
                                                b.clear(c['FR_ENC_KEY'])
                                                b.copy(c['FR_ENC_NAME_H'],
                                                       c['FR_ENC_KEY'], SCRATCH)
                                                b.clear(c['FR_ENC_TMP2'])
                                                b.copy(c['FR_ENC_NAME_L'],
                                                       c['FR_ENC_TMP2'], SCRATCH)
                                                for _ in range(8):
                                                    self._dbl('FR_ENC_TMP2')
                                                b.copy(c['FR_ENC_TMP2'],
                                                       c['FR_ENC_KEY'], SCRATCH)
                                                # unicode por defecto = codigo
                                                b.clear(c['FR_ENC_UC'])
                                                b.copy(c['FR_ENC_CODE'],
                                                       c['FR_ENC_UC'], SCRATCH)
                                                for kk, uu in sorted(
                                                        _AGL_KEY_A_UNICODE.items()):
                                                    self._igual_k('FR_ENC_KEY', kk, 'FR_ENC_OK')
                                                    def pon(uu=uu):
                                                        b.clear(c['FR_ENC_UC'])
                                                        b.set(c['FR_ENC_UC'], uu)
                                                    pars.si('FR_ENC_OK', pon)
                                                # escribir si codigo < 256
                                                pars.menor('FR_ENC_CODE', 'C256',
                                                           'FR_ENC_OK')
                                                def escribe():
                                                    self._enc_poner_tabla(
                                                        c['FR_ENC_CODE'],
                                                        c['FR_ENC_KEY'],
                                                        c['FR_ENC_UC'])
                                                    self._ff_clave_diferencia()
                                                pars.si('FR_ENC_OK', escribe)
                                                b.add(c['FR_ENC_CODE'], 1)
                                            pars.si('FR_ENC_OK', ok)
                                            # la clave doble gasta banderas
                                            pars.poner('FR_F3', 1)
                                        pars.si('FR_F3', es_nombre)
                                        pars.es_cero('FR_F3', 'FR_F4')
                                        def numero():
                                            pars.leer_pdf('FR_T3_POS', 'FR_C')
                                            pars.es_digito('FR_C', 'FR_F4')
                                            def dig():
                                                pars.leer_entero(
                                                    'FR_T3_POS', 'FR_ENC_CODE',
                                                    'FR_ENC_OK')
                                            pars.si('FR_F4', dig)
                                            pars.es_cero('FR_F4', 'FR_F1')
                                            def otro():
                                                b.add(c['FR_T3_POS'], 1)
                                            pars.si('FR_F1', otro)
                                        pars.si('FR_F4', numero)
                                    pars.si('FR_F3', sigue)
                                pars.si('FR_F1', dentro)
                            b.while_(c['FR_ENC_LOOP'], vuelta)
                        pars.si('FR_F1', arr)
                    pars.si('FR_T3_FOUND', con_dif)
                pars.si('FR_F2', dict_o_ref)
            pars.si('FR_F1', dentro)
        pars.si('FR_ENC_FOUND', hay)
        for n in ('FR_ENC_POS', 'FR_ENC_FOUND', 'FR_ENC_POS2', 'FR_ENC_OK',
                  'FR_ENC_LOOP', 'FR_ENC_TMP', 'FR_ENC_TMP2', 'FR_ENC_TMP3'):
            b.clear(c[n])

    # ------------------------------------------------------------------
    # Type3: localizacion del CharProc por codigo y Recursos de la fuente
    # ------------------------------------------------------------------
    def _leer_t3_res(self):
        pars = self.pars; b = self.b; c = self.c
        b.clear(c['FR_T3_RES'])
        pars.scan_key_dict('FR_OBJ', b'/Resources', 'FR_T3_POS',
                      'FR_T3_FOUND')

        def hay():
            pars.saltar_ws('FR_T3_POS')
            pars.leer_pdf('FR_T3_POS', 'FR_C')
            pars.igual('FR_C', 60, 'FR_F1')
            def inline():
                b.clear(c['FR_T3_RES'])
                b.copy(c['FR_T3_POS'], c['FR_T3_RES'], SCRATCH)
            pars.si('FR_F1', inline)
            pars.es_cero('FR_F1', 'FR_F2')
            def ref():
                self._resolver_ref('FR_T3_POS', 'FR_T3_RES')
            pars.si('FR_F2', ref)
        pars.si('FR_T3_FOUND', hay)

    def localizar_charproc(self, code_addr):
        """Busca el CharProc del codigo actual en /CharProcs.

        Deja FR_T3_CP_OK=1 y FR_T3_CP_OFF=offset del objeto stream si existe;
        si no, FR_T3_CP_OK=0.
        """
        pars = self.pars; b = self.b; c = self.c
        b.clear(c['FR_T3_CP_OK']); b.clear(c['FR_T3_CP_OFF'])
        b.clear(c['FR_ENC_CODE'])
        b.copy(code_addr, c['FR_ENC_CODE'], SCRATCH)
        # leer clave de la tabla de codificacion
        b.clear(c['FR_T3_CP_KEY']); b.clear(c['FR_ENC_TMP3'])
        inflate.leer_dinamico(b, FF_CLAVE_LOG, c['FR_ENC_CODE'],
                              c['FR_T3_CP_KEY'], c['FR_ENC_TMP3'])
        # si clave==0 no hay glifo
        pars.menor('FR_T3_CP_KEY', 'C1', 'FR_F2')  # 1 si <1 -> cero
        def nada():
            b.clear(c['FR_T3_CP_OK'])
        pars.si('FR_F2', nada)
        pars.es_cero('FR_F2', 'FR_F3')

        def buscar():
            pars.scan_key_dict('FR_OBJ', b'/CharProcs', 'FR_T3_POS',
                          'FR_T3_FOUND')
            def hay():
                pars.saltar_ws('FR_T3_POS')
                pars.leer_pdf('FR_T3_POS', 'FR_C')
                pars.igual('FR_C', 60, 'FR_F1')
                def inline():
                    b.clear(c['FR_T3_OBJ'])
                    b.copy(c['FR_T3_POS'], c['FR_T3_OBJ'], SCRATCH)
                pars.si('FR_F1', inline)
                pars.es_cero('FR_F1', 'FR_F2')
                def ref():
                    self._resolver_ref('FR_T3_POS', 'FR_T3_OBJ')
                pars.si('FR_F2', ref)
                # recorrer el diccionario buscando /nombre con la clave
                b.clear(c['FR_ENC_LOOP']); b.set(c['FR_ENC_LOOP'], 8192)
                b.clear(c['FR_T3_CP_OK'])
                def vuelta():
                    b.sub(c['FR_ENC_LOOP'], 1)
                    # salir si ya encontrado
                    f_en = 'FR_T3_CP_OK'
                    pars.igual(f_en, 0, 'FR_F1')
                    def seguir():
                        pars.menor('FR_T3_OBJ', 'LEN', 'FR_F2')
                        def dentro():
                            pars.saltar_ws('FR_T3_OBJ')
                            pars.menor('FR_T3_OBJ', 'LEN', 'FR_ENC_OK')
                            pars.es_cero('FR_ENC_OK', 'FR_F1')
                            def fuera_scan():
                                b.clear(c['FR_ENC_LOOP'])
                            pars.si('FR_F1', fuera_scan)
                            def lee():
                                pars.leer_pdf('FR_T3_OBJ', 'FR_C')
                                pars.igual('FR_C', 47, 'FR_ENC_OK')
                                def es_nombre():
                                    b.add(c['FR_T3_OBJ'], 1)
                                    self._consumir_nombre_doble(
                                        'FR_T3_OBJ', 'FR_LEN', 'FR_H1',
                                        'FR_H2', 'FR_ENC_OK')
                                    def ok():
                                        self._clave_desde_hash(
                                            'FR_KEY', 'FR_H1', 'FR_H2',
                                            'FR_LEN')
                                        pars.celdas_iguales(
                                            'FR_KEY', 'FR_T3_CP_KEY',
                                            'FR_ENC_OK')
                                        def match():
                                            pars.saltar_ws('FR_T3_OBJ')
                                            pars.parsear_ref(
                                                'FR_T3_OBJ', 'FR_T3_CP_NUM',
                                                'FR_ENC_OK')
                                            def ref_ok():
                                                pars.buscar_off(
                                                    'FR_T3_CP_NUM',
                                                    'FR_T3_CP_OFF',
                                                    'FR_ENC_OK')
                                                def ok2():
                                                    b.set(c['FR_T3_CP_OK'], 1)
                                                    b.clear(c['FR_ENC_LOOP'])
                                                pars.si('FR_ENC_OK', ok2)
                                            pars.si('FR_ENC_OK', ref_ok)
                                        pars.si('FR_ENC_OK', match)
                                    pars.si('FR_ENC_OK', ok)
                                pars.si('FR_ENC_OK', es_nombre)
                                pars.es_cero('FR_ENC_OK', 'FR_F1')
                                def no_nom():
                                    b.add(c['FR_T3_OBJ'], 1)
                                pars.si('FR_F1', no_nom)
                            pars.si('FR_ENC_OK', lee)
                        pars.si('FR_F2', dentro)
                    pars.si('FR_F1', seguir)
                b.while_(c['FR_ENC_LOOP'], vuelta)
            pars.si('FR_T3_FOUND', hay)
        pars.si('FR_F3', buscar)
        b.clear(c['FR_ENC_CODE'])

    def preparar_charproc(self, code_addr):
        """Prepara el CharProc del codigo actual (deja CP_OK/CP_OFF)."""
        pars = self.pars; b = self.b; c = self.c
        self.localizar_charproc(code_addr)
        pars.es_cero('FR_T3_CP_OK', 'FR_F1')
        def no_hay():
            b.set(self.st['FR_NO_DRAW'], 1)
        pars.si('FR_F1', no_hay)
    # Fuentes estándar (AFM, codificaciones, Differences, sustitución)
    # ------------------------------------------------------------------
    def _setc(self, nombre, val):
        """Pone la celda de trabajo/estática `nombre` a `val` (BF puro)."""
        inflate.poner(self.b, self.c[nombre], int(val), self.c['FR_TMP'])

    def _add_const(self, nombre, val):
        resto = int(val)
        while resto > 2000:
            self.b.add(self.c[nombre], 2000)
            resto -= 2000
        if resto:
            self.b.add(self.c[nombre], resto)

    def _sub_const(self, nombre, val):
        resto = int(val)
        while resto > 2000:
            self.b.sub(self.c[nombre], 2000)
            resto -= 2000
        if resto:
            self.b.sub(self.c[nombre], resto)

    def _dyn_leer(self, base, idx_nombre, out_nombre):
        inflate.leer_dinamico(self.b, base, self.c[idx_nombre],
                              self.c[out_nombre], self.c['FR_TMP'])
        self.b.clear(self.c['FR_TMP'])

    def _dyn_escribir(self, base, idx_nombre, val_nombre):
        inflate.escribir_dinamico(self.b, base, self.c[idx_nombre],
                                  self.c[val_nombre], self.c['FR_TMP'])
        self.b.clear(self.c['FR_TMP'])

    def emitir_inicializacion_tablas(self):
        """Rellena una vez las tablas estáticas de las fuentes estándar.

        Son constantes de generación: se escriben en sus celdas de la arena
        en orden de dirección creciente y con la celda temporal FR_TAB_TMP
        pegada a la tabla, para que el puntero BF sólo haga saltos cortos
        (BF puro; en bf2c cada asignación es O(1)).
        """
        b = self.b
        c = self.c
        datos = _fe.datos_bf()
        items = []
        if self.contornos_cb is not None:
            # Las fuentes cargadas valen para toda la sesión, pero no lo
            # resuelto con cada diccionario: los de un ObjStm cambian de sitio
            # de una página a otra.
            import fuentes_contornos_runtime as fcr
            for k in range(FF_RANURAS):
                b.clear(fcr.disposicion()['FF_DIC%d' % k])
        for gid, asc in enumerate(datos['gid_ascii']):
            if asc:
                items.append((FR_GID_ASCII + gid, asc))
        for slot, key in enumerate(datos['nombre_keys']):
            if key:
                items.append((FR_NOMBRE_KEYS + slot, key))
        for slot, val in enumerate(datos['nombre_vals']):
            if val:
                items.append((FR_NOMBRE_VALS + slot, val))
        for idx, val in enumerate(datos['uni']):
            if val:
                items.append((FR_UNI_TAB + idx, val))
        # Escribir en orden creciente de direccion permite usar la celda
        # siguiente (todavia a cero) como temporal pegado a la escritura,
        # en vez de saltar en cada digito a FR_TAB_TMP.
        items.sort()
        for addr, val in items:
            tmp = addr + 1 if addr + 1 < FR_TAB_TMP else FR_TAB_TMP
            inflate.poner(b, addr, int(val), tmp)
        if self.contornos_cb is not None:
            for addr, val in constantes_ff():
                inflate.poner(b, addr, val, FF_FIN)
        b.clear(c['FR_TMP'])

    def _hash_paso(self, h_nombre, mult, ch_nombre):
        """h = (h * mult + ch) mod 251; conserva ch."""
        b = self.b
        c = self.c
        h = c[h_nombre]
        tmp = c['FR_TMP3']
        b.clear(tmp)
        for _ in range(mult):
            b.copy(h, tmp, c['FR_TMP'])
        b.clear(h)
        b.move(tmp, h)
        b.copy(c[ch_nombre], h, c['FR_TMP'])
        for _ in range(mult + 2):
            self.pars.menor(h_nombre, 'RT_C251', 'FR_F4')
            self.pars.no('FR_F4', 'FR_F3')
            def resta():
                b.sub(h, 251)
            self.pars.si('FR_F3', resta)

    def _consumir_nombre_doble(self, pos_nombre, out_len, out_h1, out_h2,
                               ok_nombre):
        """Lee un nombre PDF (pos tras '/') con hash mod251 *5 y *7."""
        b = self.b
        c = self.c
        pars = self.pars
        for n in (out_len, out_h1, out_h2, ok_nombre):
            self._setc(n, 0)
        b.set(c['FR_FLAG'], 1)
        def cuerpo():
            b.clear(c['FR_FLAG'])
            pars.menor(pos_nombre, 'LEN', 'FR_F1')
            def dentro():
                pars.leer_pdf(pos_nombre, 'FR_C')
                pars._es_delim('FR_C', 'FR_F1')
                pars.no('FR_F1', 'FR_F2')
                def sigue():
                    pars.menor(out_len, 'C256', 'FR_F3')
                    def paso():
                        self._hash_paso(out_h1, 5, 'FR_C')
                        self._hash_paso(out_h2, 7, 'FR_C')
                        b.add(c[out_len], 1)
                        b.add(c[pos_nombre], 1)
                        b.set(c['FR_FLAG'], 1)
                    pars.si('FR_F3', paso)
                pars.si('FR_F2', sigue)
            pars.si('FR_F1', dentro)
        b.while_(c['FR_FLAG'], cuerpo)
        pars.es_cero(out_len, 'FR_F1')
        pars.no('FR_F1', 'FR_F2')
        pars.menor(out_len, 'C256', 'FR_F3')
        pars.y('FR_F2', 'FR_F3', ok_nombre)
        for n in ('FR_C', 'FR_FLAG', 'FR_F1', 'FR_F2', 'FR_F3'):
            b.clear(c[n])

    def _clave_desde_hash(self, out_nombre, h1_nombre, h2_nombre, len_nombre):
        """out = h1 + 251*h2 + (len << 16)."""
        b = self.b
        c = self.c
        out = c[out_nombre]
        b.clear(out)
        b.copy(c[h1_nombre], out, c['FR_TMP'])
        b.clear(c['FR_ITER'])
        b.copy(c[h2_nombre], c['FR_ITER'], c['FR_TMP'])
        def suma251():
            b.add(out, 251)
            b.sub(c['FR_ITER'], 1)
        b.while_(c['FR_ITER'], suma251)
        b.clear(c['FR_B'])
        b.copy(c[len_nombre], c['FR_B'], c['FR_TMP'])
        for _ in range(16):
            b.clear(c['FR_NEW'])
            b.copy(c['FR_B'], c['FR_NEW'], c['FR_TMP'])
            b.move(c['FR_NEW'], c['FR_B'])
        b.copy(c['FR_B'], out, c['FR_TMP'])
        b.clear(c['FR_B'])
        b.clear(c['FR_TMP'])

    def _slot_de_hash(self, h1_nombre, h2_nombre, len_nombre):
        """FR_SLOT = (h1 + 251*h2 + 257*len) & 1023."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c['FR_SLOT'])
        b.copy(c[h1_nombre], c['FR_SLOT'], c['FR_TMP'])
        b.clear(c['FR_ITER'])
        b.copy(c[h2_nombre], c['FR_ITER'], c['FR_TMP'])
        def suma251():
            b.add(c['FR_SLOT'], 251)
            b.sub(c['FR_ITER'], 1)
        b.while_(c['FR_ITER'], suma251)
        b.clear(c['FR_ITER'])
        b.copy(c[len_nombre], c['FR_ITER'], c['FR_TMP'])
        def suma257():
            b.add(c['FR_SLOT'], 257)
            b.sub(c['FR_ITER'], 1)
        b.while_(c['FR_ITER'], suma257)
        self._setc('FR_N', 1024)
        b.set(c['FR_FLAG'], 1)
        def mod():
            b.clear(c['FR_FLAG'])
            pars.menor('FR_SLOT', 'FR_N', 'FR_F1')
            pars.no('FR_F1', 'FR_F2')
            def resta():
                b.sub(c['FR_SLOT'], 1024)
                b.set(c['FR_FLAG'], 1)
            pars.si('FR_F2', resta)
        b.while_(c['FR_FLAG'], mod)
        b.clear(c['FR_N'])
        b.clear(c['FR_FLAG'])

    def _gid_por_nombre_hash(self, h1_nombre, h2_nombre, len_nombre):
        """Busca el nombre (hash doble) en la tabla abierta -> FR_GID."""
        b = self.b
        c = self.c
        pars = self.pars
        self._clave_desde_hash('FR_KEY', h1_nombre, h2_nombre, len_nombre)
        self._slot_de_hash(h1_nombre, h2_nombre, len_nombre)
        self._setc('FR_GID', 0)
        self._setc('FR_N', 1024)
        self._setc('FR_FOUND', 1024)
        b.set(c['FR_FLAG'], 1)
        def paso():
            b.clear(c['FR_FLAG'])
            b.clear(c['FR_IDX'])
            b.copy(c['FR_SLOT'], c['FR_IDX'], c['FR_TMP'])
            self._dyn_leer(FR_NOMBRE_KEYS, 'FR_IDX', 'FR_B')
            pars.es_cero('FR_B', 'FR_F1')
            pars.no('FR_F1', 'FR_F2')
            def no_vacio():
                pars.celdas_iguales('FR_B', 'FR_KEY', 'FR_F3')
                def acierta():
                    b.clear(c['FR_IDX'])
                    b.copy(c['FR_SLOT'], c['FR_IDX'], c['FR_TMP'])
                    self._dyn_leer(FR_NOMBRE_VALS, 'FR_IDX', 'FR_GID')
                    b.clear(c['FR_FOUND'])
                pars.si('FR_F3', acierta)
                def no_acierta():
                    b.add(c['FR_SLOT'], 1)
                    pars.menor('FR_SLOT', 'FR_N', 'FR_F3')
                    def reset():
                        b.clear(c['FR_SLOT'])
                    pars.si_cero('FR_F3', reset)
                    b.sub(c['FR_FOUND'], 1)
                    pars.es_cero('FR_FOUND', 'FR_F3')
                    def fin():
                        b.clear(c['FR_FLAG'])
                    pars.si('FR_F3', fin)
                    pars.no('FR_F3', 'FR_F4')
                    def sigue():
                        b.set(c['FR_FLAG'], 1)
                    pars.si('FR_F4', sigue)
                pars.si_cero('FR_F3', no_acierta)
            pars.si('FR_F2', no_vacio)
        b.while_(c['FR_FLAG'], paso)
        for n in ('FR_B', 'FR_KEY', 'FR_FOUND', 'FR_N', 'FR_FLAG'):
            b.clear(c[n])

    def _gid_uni_cp(self, cp_nombre, out_nombre='FR_GID'):
        """FR_GID = tabla densa uni(cp) (0 si fuera de rango o sin glifo)."""
        b = self.b
        c = self.c
        pars = self.pars
        self._setc('FR_F1', 0)
        self._setc('FR_F2', 0)
        self._setc('FR_F3', 0)
        self._setc('FR_F4', 0)
        self._setc('FR_TMP2', 0x0600)
        pars.menor(cp_nombre, 'FR_TMP2', 'FR_F1')       # cp < 0x600
        self._setc('FR_TMP2', 0x2000)
        pars.menor(cp_nombre, 'FR_TMP2', 'FR_F2')       # cp < 0x2000
        pars.no('FR_F2', 'FR_F3')                       # cp >= 0x2000
        self._setc('FR_TMP2', 0x2300)
        pars.menor(cp_nombre, 'FR_TMP2', 'FR_F4')       # cp < 0x2300
        pars.y('FR_F3', 'FR_F4', 'FR_F3')               # 0x2000 <= cp < 0x2300
        b.clear(c['FR_IDX'])
        def rango1():
            b.copy(c[cp_nombre], c['FR_IDX'], c['FR_TMP'])
        pars.si('FR_F1', rango1)
        def rango2():
            b.copy(c[cp_nombre], c['FR_IDX'], c['FR_TMP'])
            self._sub_const('FR_IDX', 0x2000)
            self._add_const('FR_IDX', 0x0600)
        pars.si('FR_F3', rango2)
        pars.o('FR_F1', 'FR_F3', 'FR_F2')
        b.clear(c[out_nombre])
        def leer():
            self._dyn_leer(FR_UNI_TAB, 'FR_IDX', out_nombre)
        pars.si('FR_F2', leer)
        for n in ('FR_IDX', 'FR_F1', 'FR_F2', 'FR_F3', 'FR_F4'):
            b.clear(c[n])

    def _valor_hex(self, ch_nombre, out_nombre):
        """out = valor 0..15 de un dígito hexadecimal, o 0."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c[out_nombre])
        # 0..9
        self._setc('FR_TMP2', 48)
        pars.menor(ch_nombre, 'FR_TMP2', 'FR_F1')
        self._setc('FR_TMP2', 58)
        pars.menor(ch_nombre, 'FR_TMP2', 'FR_F2')
        pars.no('FR_F1', 'FR_F3')
        pars.y('FR_F3', 'FR_F2', 'FR_F1')
        def digito():
            b.copy(c[ch_nombre], c[out_nombre], c['FR_TMP'])
            b.sub(c[out_nombre], 48)
        pars.si('FR_F1', digito)
        # A..F
        self._setc('FR_TMP2', 65)
        pars.menor(ch_nombre, 'FR_TMP2', 'FR_F1')
        self._setc('FR_TMP2', 71)
        pars.menor(ch_nombre, 'FR_TMP2', 'FR_F2')
        pars.no('FR_F1', 'FR_F3')
        pars.y('FR_F3', 'FR_F2', 'FR_F1')
        def mayus():
            b.copy(c[ch_nombre], c[out_nombre], c['FR_TMP'])
            b.sub(c[out_nombre], 55)
        pars.si('FR_F1', mayus)
        # a..f
        self._setc('FR_TMP2', 97)
        pars.menor(ch_nombre, 'FR_TMP2', 'FR_F1')
        self._setc('FR_TMP2', 103)
        pars.menor(ch_nombre, 'FR_TMP2', 'FR_F2')
        pars.no('FR_F1', 'FR_F3')
        pars.y('FR_F3', 'FR_F2', 'FR_F1')
        def minus():
            b.copy(c[ch_nombre], c[out_nombre], c['FR_TMP'])
            b.sub(c[out_nombre], 87)
        pars.si('FR_F1', minus)
        for n in ('FR_F1', 'FR_F2', 'FR_F3'):
            b.clear(c[n])

    def _leer_hex4(self, pos_nombre, out_cp_nombre):
        """Lee 4 dígitos hex desde pos_nombre y avanza pos."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c[out_cp_nombre])
        for _ in range(4):
            pars.menor(pos_nombre, 'LEN', 'FR_F1')
            def paso():
                pars.leer_pdf(pos_nombre, 'FR_CH')
                self._valor_hex('FR_CH', 'FR_H1')
                # cp = cp*16 + v
                for _k in range(4):
                    b.clear(c['FR_B'])
                    b.copy(c[out_cp_nombre], c['FR_B'], c['FR_TMP'])
                    b.move(c['FR_B'], c[out_cp_nombre])
                b.copy(c['FR_H1'], c[out_cp_nombre], c['FR_TMP'])
                b.add(c[pos_nombre], 1)
            pars.si('FR_F1', paso)
        for n in ('FR_CH', 'FR_H1', 'FR_F1', 'FR_B'):
            b.clear(c[n])

    def _gid_dif_nombre(self, inicio_nombre, len_nombre):
        """Para un nombre no hallado en AGL: prueba uniXXXX / uXXXX -> FR_GID."""
        b = self.b
        c = self.c
        pars = self.pars
        pars.celdas_iguales('FR_GID', 'FR_ZERO', 'FR_F1')
        def buscar():
            pars.menor(inicio_nombre, 'LEN', 'FR_F2')
            def hay():
                b.clear(c['FR_NEW'])
                b.copy(c[inicio_nombre], c['FR_NEW'], c['FR_TMP'])
                pars.leer_pdf('FR_NEW', 'FR_CH')
                # es_uni = (ch=='u' && len>=7), es_u = (ch=='u' && len>=5)
                pars.igual('FR_CH', 117, 'FR_FOUND')
                self._setc('FR_TMP2', 7)
                pars.menor(len_nombre, 'FR_TMP2', 'FR_F1')  # len < 7
                pars.no('FR_F1', 'FR_F3')
                pars.y('FR_FOUND', 'FR_F3', 'FR_F1')        # es_uni
                self._setc('FR_TMP2', 5)
                pars.menor(len_nombre, 'FR_TMP2', 'FR_F2')  # len < 5
                pars.no('FR_F2', 'FR_F3')
                pars.y('FR_FOUND', 'FR_F3', 'FR_SIG')       # es_u
                def uni():
                    b.clear(c['FR_NEW'])
                    b.copy(c[inicio_nombre], c['FR_NEW'], c['FR_TMP'])
                    b.add(c['FR_NEW'], 1)
                    pars.leer_pdf('FR_NEW', 'FR_CH')
                    pars.igual('FR_CH', 110, 'FR_F1')
                    def dos():
                        b.add(c['FR_NEW'], 1)
                        pars.leer_pdf('FR_NEW', 'FR_CH')
                        pars.igual('FR_CH', 105, 'FR_F1')
                        def tres():
                            b.add(c['FR_NEW'], 1)
                            self._leer_hex4('FR_NEW', 'FR_CP')
                            self._gid_uni_cp('FR_CP')
                        pars.si('FR_F1', tres)
                    pars.si('FR_F1', dos)
                pars.si('FR_F1', uni)
                pars.celdas_iguales('FR_GID', 'FR_ZERO', 'FR_KEY')
                pars.y('FR_SIG', 'FR_KEY', 'FR_KEY')
                def u():
                    b.clear(c['FR_NEW'])
                    b.copy(c[inicio_nombre], c['FR_NEW'], c['FR_TMP'])
                    b.add(c['FR_NEW'], 1)
                    self._leer_hex4('FR_NEW', 'FR_CP')
                    self._gid_uni_cp('FR_CP')
                pars.si('FR_KEY', u)
            pars.si('FR_F2', hay)
        pars.si('FR_F1', buscar)
        for n in ('FR_F1', 'FR_F2', 'FR_F3', 'FR_FOUND', 'FR_SIG', 'FR_KEY',
                  'FR_NEW', 'FR_CH', 'FR_CP'):
            b.clear(c[n])

    def _leer_missing_width(self, obj_nombre):
        """Lee /MissingWidth de obj_nombre (o 0) a la estática FR_MISSING."""
        pars = self.pars
        c = self.c
        self._st_set('FR_MISSING', 0)
        pars.scan_key_dict(obj_nombre, b'/MissingWidth', 'FR_POS',
                      'FR_FOUND')
        def hay():
            pars.saltar_ws('FR_POS')
            pars.leer_entero('FR_POS', 'FR_N', 'FR_OK')
            def ok():
                self._st_from('FR_MISSING', c['FR_N'])
            pars.si('FR_OK', ok)
        pars.si('FR_FOUND', hay)
        self.b.clear(self.c['FR_N'])
        self.b.clear(self.c['FR_OK'])

    def _cargar_tabla_encoding(self):
        """Carga la tabla código->gid de FR_ENC (perezosa por Tf)."""
        b = self.b
        c = self.c
        datos = _fe.datos_bf()
        tmp = FR_TAB_TMP
        for eid in range(FR_NENC):
            self._st_eq('FR_ENC', eid, 'FR_F1')
            def carga(eid=eid):
                base = FR_ENC_TAB + eid * 256
                for code, gid in enumerate(datos['enc'][eid]):
                    if gid:
                        inflate.poner(b, base + code, gid, tmp)
            self.pars.si('FR_F1', carga)
        b.clear(c['FR_F1'])

    def _cargar_tabla_anchos(self):
        """Carga los anchos AFM de la fuente FR_STD (ids 4..13)."""
        b = self.b
        c = self.c
        datos = _fe.datos_bf()
        tmp = FR_TAB_TMP
        for fid in range(4, 14):
            self._st_eq('FR_STD', fid + 1, 'FR_F1')
            def carga(fid=fid):
                base = FR_WTAB_AFM + (fid - 4) * FR_NG
                for gid in sorted(datos['anchos'][fid]):
                    w = datos['anchos'][fid][gid]
                    if w:
                        inflate.poner(b, base + gid, w, tmp)
            self.pars.si('FR_F1', carga)
        b.clear(c['FR_F1'])

    def _ancho_afm_gid(self, gid_nombre, out_nombre):
        """out = ancho AFM del gid en la fuente FR_STD (Courier = 600)."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c[out_nombre])
        # Si gid == 0 -> MissingWidth.
        pars.celdas_iguales(gid_nombre, 'FR_ZERO', 'FR_F1')
        def sin_glifo():
            self._st_to(c[out_nombre], 'FR_MISSING')
        pars.si('FR_F1', sin_glifo)
        pars.no('FR_F1', 'FR_F2')
        def con_glifo():
            # font_id = FR_STD - 1
            b.clear(c['FR_ITER'])
            b.copy(c['FR_STD'], c['FR_ITER'], c['FR_TMP'])
            b.sub(c['FR_ITER'], 1)
            # ¿Courier? (font_id < 4)
            self._setc('FR_N', 4)
            pars.menor('FR_ITER', 'FR_N', 'FR_F1')
            def courier():
                self._setc(out_nombre, 600)
            pars.si('FR_F1', courier)
            pars.no('FR_F1', 'FR_F3')
            def otro():
                # offset = (font_id-4)*FR_NG + gid
                b.sub(c['FR_ITER'], 4)
                b.clear(c['FR_IDX'])
                def suma():
                    self._add_const('FR_IDX', FR_NG)
                    b.sub(c['FR_ITER'], 1)
                b.while_(c['FR_ITER'], suma)
                b.copy(c[gid_nombre], c['FR_IDX'], c['FR_TMP'])
                self._dyn_leer(FR_WTAB_AFM, 'FR_IDX', out_nombre)
            pars.si('FR_F3', otro)
            b.clear(c['FR_IDX'])
        pars.si('FR_F2', con_glifo)
        for n in ('FR_F1', 'FR_F2', 'FR_F3', 'FR_N', 'FR_ITER', 'FR_IDX'):
            b.clear(c[n])

    def _materializar_tabla_estandar(self):
        """FR_WTAB_LOG[c] = ancho AFM de FR_STD/FR_ENC y FR_CODE_GID[c]."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c['FR_I'])
        self._setc('FR_REM', 256)
        def paso():
            # FR_IDX = FR_ENC*256 + code
            b.clear(c['FR_IDX'])
            b.copy(c['FR_ENC'], c['FR_IDX'], c['FR_TMP'])
            for _ in range(8):
                b.clear(c['FR_NEW'])
                b.copy(c['FR_IDX'], c['FR_NEW'], c['FR_TMP'])
                b.move(c['FR_NEW'], c['FR_IDX'])
            b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
            self._dyn_leer(FR_ENC_TAB, 'FR_IDX', 'FR_GID')
            # CODE_GID[code] = gid
            b.clear(c['FR_IDX'])
            b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
            self._dyn_escribir(FR_CODE_GID, 'FR_IDX', 'FR_GID')
            # ancho
            self._ancho_afm_gid('FR_GID', 'FR_W')
            b.clear(c['FR_IDX'])
            b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
            self._dyn_escribir(FR_WTAB_LOG, 'FR_IDX', 'FR_W')
            b.add(c['FR_I'], 1)
            b.sub(c['FR_REM'], 1)
        b.while_(c['FR_REM'], paso)
        for n in ('FR_I', 'FR_REM', 'FR_IDX', 'FR_GID', 'FR_W', 'FR_NEW',
                  'FR_TMP'):
            b.clear(c[n])

    def _parsear_encoding(self):
        """Lee /Encoding (nombre, dict o referencia) y fija FR_ENC."""
        b = self.b
        c = self.c
        pars = self.pars
        self._st_set('FR_ENC', 0)
        self._st_eq('FR_STD', 13, 'FR_F1')       # Symbol (id 12)
        pars.si('FR_F1', lambda: self._st_set('FR_ENC', 4))
        self._st_eq('FR_STD', 14, 'FR_F1')       # ZapfDingbats (id 13)
        pars.si('FR_F1', lambda: self._st_set('FR_ENC', 5))
        b.clear(c['FR_ENC_OBJ'])
        pars.scan_key_dict('FR_OBJ', b'/Encoding', 'FR_POS', 'FR_FOUND')
        def hay():
            pars.saltar_ws('FR_POS')
            pars.menor('FR_POS', 'LEN', 'FR_SIG')
            def dentro():
                pars.leer_pdf('FR_POS', 'FR_C')
                pars.igual('FR_C', 47, 'FR_SIG')
                def nombre():
                    b.add(c['FR_POS'], 1)
                    b.clear(c['FR_ENC_OBJ'])
                    self._consumir_nombre_doble('FR_POS', 'FR_LEN', 'FR_H1',
                                                'FR_H2', 'FR_OK')
                    def ok():
                        self._clave_desde_hash('FR_KEY', 'FR_H1', 'FR_H2',
                                               'FR_LEN')
                        for eid, enombre in enumerate(_fe.ENCODINGS_PDF):
                            clave = _fe.clave_nombre(enombre)
                            self._setc('FR_TMP2', clave)
                            pars.celdas_iguales('FR_KEY', 'FR_TMP2', 'FR_F2')
                            def pon(eid=eid):
                                self._st_set('FR_ENC', eid)
                            pars.si('FR_F2', pon)
                    pars.si('FR_OK', ok)
                pars.si('FR_SIG', nombre)
                def no_nombre():
                    pars.igual('FR_C', 60, 'FR_SIG')   # '<<' dict inline
                    def dict_inline():
                        pars.copiar('FR_POS', 'FR_ENC_OBJ')
                    pars.si('FR_SIG', dict_inline)
                    def ref():
                        pars.copiar('FR_POS', 'FR_NEW')
                        pars.parsear_ref('FR_NEW', 'FR_N', 'FR_OK2')
                        def res():
                            pars.resolver_objeto_off('FR_N', 'FR_ENC_OBJ',
                                                          'FR_OK')
                        pars.si('FR_OK2', res)
                    pars.si_cero('FR_SIG', ref)
                pars.si_cero('FR_SIG', no_nombre)
            pars.si('FR_SIG', dentro)
        pars.si('FR_FOUND', hay)
        # Si es diccionario (inline o resuelto), lee /BaseEncoding.
        pars.es_cero('FR_ENC_OBJ', 'FR_F1')
        pars.no('FR_F1', 'FR_SIG')
        def con_dict():
            pars.scan_key_dict('FR_ENC_OBJ', b'/BaseEncoding', 'FR_POS',
                          'FR_FOUND')
            def base():
                pars.saltar_ws('FR_POS')
                pars.menor('FR_POS', 'LEN', 'FR_SIG')
                def dentro():
                    pars.leer_pdf('FR_POS', 'FR_C')
                    pars.igual('FR_C', 47, 'FR_SIG')
                    def nombre():
                        b.add(c['FR_POS'], 1)
                        self._consumir_nombre_doble('FR_POS', 'FR_LEN',
                                                    'FR_H1', 'FR_H2', 'FR_OK')
                        def ok():
                            self._clave_desde_hash('FR_KEY', 'FR_H1', 'FR_H2',
                                                   'FR_LEN')
                            for eid, enombre in enumerate(_fe.ENCODINGS_PDF):
                                clave = _fe.clave_nombre(enombre)
                                self._setc('FR_TMP2', clave)
                                pars.celdas_iguales('FR_KEY', 'FR_TMP2',
                                                    'FR_F3')
                                def pon(eid=eid):
                                    self._st_set('FR_ENC', eid)
                                pars.si('FR_F3', pon)
                        pars.si('FR_OK', ok)
                    pars.si('FR_SIG', nombre)
                pars.si('FR_SIG', dentro)
            pars.si('FR_FOUND', base)
        pars.si('FR_SIG', con_dict)
        self._cargar_tabla_encoding()
        self._cargar_tabla_anchos()
        self._materializar_tabla_estandar()
        for n in ('FR_POS', 'FR_FOUND', 'FR_C', 'FR_OK',
                  'FR_H1', 'FR_H2', 'FR_LEN', 'FR_KEY', 'FR_F1', 'FR_F2',
                  'FR_F3', 'FR_F4', 'FR_NEW', 'FR_SIG'):
            b.clear(c[n])

    def _parsear_differences(self):
        """Aplica /Differences del diccionario /Encoding (si existe)."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c['FR_FOUND'])
        pars.es_cero('FR_ENC_OBJ', 'FR_F1')
        pars.no('FR_F1', 'FR_F2')
        def con_dict():
            pars.scan_key_dict('FR_ENC_OBJ', b'/Differences', 'FR_POS',
                          'FR_FOUND')
        pars.si('FR_F2', con_dict)
        def hay():
            pars.saltar_ws('FR_POS')
            pars.leer_pdf('FR_POS', 'FR_C')
            pars.igual('FR_C', 91, 'FR_F1')
            def arr():
                b.add(c['FR_POS'], 1)
                b.clear(c['FR_ACC'])      # código actual
                self._setc('FR_REM', 2048)
                b.set(c['FR_FLAG'], 1)
                def paso():
                    b.clear(c['FR_FLAG'])
                    pars.saltar_ws('FR_POS')
                    pars.menor('FR_POS', 'LEN', 'FR_F1')
                    def dentro():
                        pars.leer_pdf('FR_POS', 'FR_C')
                        pars.igual('FR_C', 93, 'FR_F2')   # ']'
                        def fin():
                            b.clear(c['FR_FLAG'])
                        pars.si('FR_F2', fin)
                        pars.no('FR_F2', 'FR_F3')
                        def elemento():
                            pars.igual('FR_C', 47, 'FR_SIG')   # '/'
                            def nombre():
                                b.add(c['FR_POS'], 1)
                                pars.copiar('FR_POS', 'FR_POS2')
                                self._consumir_nombre_doble(
                                    'FR_POS', 'FR_LEN', 'FR_H1', 'FR_H2',
                                    'FR_OK')
                                def ok():
                                    self._gid_por_nombre_hash(
                                        'FR_H1', 'FR_H2', 'FR_LEN')
                                    self._gid_dif_nombre('FR_POS2', 'FR_LEN')
                                    b.clear(c['FR_IDX'])
                                    b.copy(c['FR_ACC'], c['FR_IDX'], c['FR_TMP'])
                                    self._dyn_escribir(FR_CODE_GID, 'FR_IDX',
                                                       'FR_GID')
                                    self._st_eq('FR_HASW', 0, 'FR_F1')
                                    def sin_widths():
                                        # /.notdef avanza como el espacio
                                        pars.es_cero('FR_GID', 'FR_F2')
                                        pars.si('FR_F2', lambda: self._setc(
                                            'FR_GID', _fe.GID['space']))
                                        self._ancho_afm_gid('FR_GID', 'FR_W')
                                        b.clear(c['FR_IDX'])
                                        b.copy(c['FR_ACC'], c['FR_IDX'],
                                               c['FR_TMP'])
                                        self._dyn_escribir(FR_WTAB_LOG,
                                                           'FR_IDX', 'FR_W')
                                    pars.si('FR_F1', sin_widths)
                                    b.add(c['FR_ACC'], 1)
                                pars.si('FR_OK', ok)
                            pars.si('FR_SIG', nombre)
                            def numero():
                                pars.leer_entero('FR_POS', 'FR_N', 'FR_OK')
                                def ok():
                                    b.clear(c['FR_ACC'])
                                    b.copy(c['FR_N'], c['FR_ACC'], c['FR_TMP'])
                                pars.si('FR_OK', ok)
                            pars.si_cero('FR_SIG', numero)
                            b.sub(c['FR_REM'], 1)
                            pars.es_cero('FR_REM', 'FR_F2')
                            def sigue():
                                b.set(c['FR_FLAG'], 1)
                            pars.si_cero('FR_F2', sigue)
                        pars.si('FR_F3', elemento)
                    pars.si('FR_F1', dentro)
                    pars.menor('FR_POS', 'LEN', 'FR_F1')
                    pars.si_cero('FR_F1', lambda: b.clear(c['FR_FLAG']))
                b.while_(c['FR_FLAG'], paso)
            pars.si('FR_F1', arr)
        pars.si('FR_FOUND', hay)
        for n in ('FR_FOUND', 'FR_FLAG', 'FR_REM', 'FR_ACC', 'FR_N', 'FR_OK',
                  'FR_F1', 'FR_F2', 'FR_F3', 'FR_F4', 'FR_C', 'FR_POS2',
                  'FR_H1', 'FR_H2', 'FR_LEN', 'FR_GID', 'FR_W', 'FR_IDX',
                  'FR_SIG', 'FR_ENC_OBJ'):
            b.clear(c[n])

    def _aplicar_missing(self):
        """Aplica /MissingWidth a los códigos fuera de [FR_WFIRST, FR_WLAST]."""
        b = self.b
        c = self.c
        pars = self.pars
        self._st_eq('FR_HASW', 1, 'FR_F1')
        def aplicar():
            b.clear(c['FR_I'])
            self._setc('FR_REM', 256)
            def paso():
                pars.menor('FR_I', 'FR_WFIRST', 'FR_F1')  # code < first
                pars.no('FR_F1', 'FR_F2')                 # code >= first
                pars.menor('FR_WLAST', 'FR_I', 'FR_F1')   # last < code
                pars.no('FR_F1', 'FR_F3')                 # code <= last
                pars.y('FR_F2', 'FR_F3', 'FR_F1')         # dentro
                def fuera():
                    self._st_to(c['FR_W'], 'FR_MISSING')
                    b.clear(c['FR_IDX'])
                    b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
                    self._dyn_escribir(FR_WTAB_LOG, 'FR_IDX', 'FR_W')
                pars.si_cero('FR_F1', fuera)
                b.add(c['FR_I'], 1)
                b.sub(c['FR_REM'], 1)
            b.while_(c['FR_REM'], paso)
            for n in ('FR_I', 'FR_REM', 'FR_W', 'FR_IDX', 'FR_F1', 'FR_F2',
                      'FR_F3'):
                b.clear(c[n])
        pars.si('FR_F1', aplicar)
        b.clear(c['FR_F1'])

    def _leer_widths_primera(self):
        """Lee /FirstChar y /Widths, fijando FR_HASW/WFIRST/WLAST."""
        # Reutiliza _leer_widths (que ahora fija las estáticas).
        pass

    def _contiene_en_nombre(self, inicio_nombre, len_nombre, patron,
                            out_nombre):
        """out = 1 si el nombre [inicio, inicio+len) contiene `patron`."""
        b = self.b
        c = self.c
        pars = self.pars
        self._setc(out_nombre, 0)
        plen = len(patron)
        b.clear(c['FR_ITER'])
        b.copy(c[len_nombre], c['FR_ITER'], c['FR_TMP'])
        self._setc('FR_TMP2', plen)
        pars.menor('FR_ITER', 'FR_TMP2', 'FR_F1')  # len < plen -> no busca
        def buscar():
            b.clear(c['FR_ITER'])
            b.copy(c[len_nombre], c['FR_ITER'], c['FR_TMP'])
            self._sub_const('FR_ITER', plen - 1)
            b.set(c['FR_FLAG'], 1)
            def vuelta():
                b.clear(c['FR_FLAG'])
                self._setc('FR_F2', 1)
                b.clear(c['FR_CP'])
                b.copy(c[inicio_nombre], c['FR_CP'], c['FR_TMP'])
                b.copy(c['FR_ITER'], c['FR_CP'], c['FR_TMP'])
                for ch in patron:
                    pars.menor('FR_CP', 'LEN', 'FR_SIG')
                    def mira(ch=ch):
                        pars.leer_pdf('FR_CP', 'FR_CH')
                        pars.igual('FR_CH', ch, 'FR_F1')
                        pars.si('FR_F1', lambda: b.add(c['FR_CP'], 1))
                        pars.si_cero('FR_F1',
                                     lambda: self._setc('FR_F2', 0))
                    pars.si('FR_SIG', mira)
                    pars.si_cero('FR_SIG', lambda: self._setc('FR_F2', 0))
                def acierta():
                    self._setc(out_nombre, 1)
                pars.si('FR_F2', acierta)
                # seguir solo si no se encontró y quedan posiciones
                pars.celdas_iguales(out_nombre, 'FR_ZERO', 'FR_F3')
                def seguir():
                    pars.es_cero('FR_ITER', 'FR_F1')
                    def quedan():
                        b.sub(c['FR_ITER'], 1)
                        b.set(c['FR_FLAG'], 1)
                    pars.si_cero('FR_F1', quedan)
                pars.si('FR_F3', seguir)
            b.while_(c['FR_FLAG'], vuelta)
        pars.si_cero('FR_F1', buscar)
        for n in ('FR_F1', 'FR_F2', 'FR_F3', 'FR_FLAG', 'FR_ITER', 'FR_CP',
                  'FR_CH', 'FR_TMP2', 'FR_SIG'):
            b.clear(c[n])

    def _leer_flags(self, out_nombre):
        """Lee /Flags (entero) de FR_DESC o FR_OBJ; 0 si no hay."""
        pars = self.pars
        self._setc(out_nombre, 0)
        pars.scan_key_dict('FR_DESC', b'/Flags', 'FR_POS', 'FR_FOUND')
        def hay():
            pars.saltar_ws('FR_POS')
            pars.leer_entero('FR_POS', 'FR_N', 'FR_OK')
            def ok():
                self.b.copy(self.c['FR_N'], self.c[out_nombre],
                            self.c['FR_TMP'])
            pars.si('FR_OK', ok)
        pars.si('FR_FOUND', hay)
        self.b.clear(self.c['FR_N'])
        self.b.clear(self.c['FR_OK'])

    def _procesar_fuente_estandar(self):
        """Detecta BaseFont/sustituye y carga métricas estándar (no embebida)."""
        b = self.b
        c = self.c
        pars = self.pars
        self._st_set('FR_STD', 0)
        self._st_set('FR_CLAS', 0)      # Times a secas
        b.clear(c['FR_ZERO'])
        b.clear(c['FR_POS2'])
        b.clear(c['FR_CNT'])
        pars.scan_key_dict('FR_OBJ', b'/BaseFont', 'FR_POS', 'FR_FOUND')
        def hay_base():
            pars.saltar_ws('FR_POS')
            pars.menor('FR_POS', 'LEN', 'FR_F1')
            def dentro():
                pars.leer_pdf('FR_POS', 'FR_C')
                pars.igual('FR_C', 47, 'FR_F2')
                def barra():
                    b.add(c['FR_POS'], 1)
                    b.clear(c['FR_NEW'])
                    b.copy(c['FR_POS'], c['FR_NEW'], c['FR_TMP'])
                    self._add_const('FR_NEW', 6)
                    pars.menor('FR_NEW', 'LEN', 'FR_F1')
                    def mira():
                        pars.leer_pdf('FR_NEW', 'FR_CH')
                        pars.igual('FR_CH', 43, 'FR_F1')
                        pars.si('FR_F1', lambda: self._add_const('FR_POS', 7))
                    pars.si('FR_F1', mira)
                    pars.copiar('FR_POS', 'FR_POS2')
                    self._consumir_nombre_doble('FR_POS', 'FR_LEN', 'FR_H1',
                                                'FR_H2', 'FR_OK')
                    def ok():
                        b.copy(c['FR_LEN'], c['FR_CNT'], c['FR_TMP'])
                        self._clave_desde_hash('FR_KEY', 'FR_H1', 'FR_H2',
                                               'FR_LEN')
                        clasicas = {_fe._hash_nombre(n) for n in _fe.CLASICAS}
                        for h1, h2, l, fid in _fe.datos_bf()['fuentes']:
                            clave = h1 + 251 * h2 + (l << 16)
                            self._setc('FR_TMP2', clave)
                            pars.celdas_iguales('FR_KEY', 'FR_TMP2',
                                                'FR_F1')
                            def pon(fid=fid, h=(h1, h2, l)):
                                self._st_set('FR_STD', fid + 1)
                                if h in clasicas:
                                    self._st_set('FR_CLAS', 1)
                            pars.si('FR_F1', pon)
                    pars.si('FR_OK', ok)
                pars.si('FR_F2', barra)
            pars.si('FR_F1', dentro)
        pars.si('FR_FOUND', hay_base)
        self._st_eq('FR_STD', 0, 'FR_F1')
        def sustituir():
            self._leer_flags('FR_B')
            self._setc('FR_H1', 0)   # mono
            self._setc('FR_H2', 0)   # serif
            self._setc('FR_LEN', 0)  # bold
            self._setc('FR_KEY', 0)  # italic
            self._setc('FR_SLOT', 0)  # sans
            # ForceBold = bit 18 (262144): si está, bold y se descuenta.
            self._setc('FR_N', 262144)
            pars.menor('FR_B', 'FR_N', 'FR_F1')
            pars.si_cero('FR_F1', lambda: (self._setc('FR_LEN', 1),
                                           self._sub_const('FR_B', 262144)))
            # bit 0 FixedPitch
            b.clear(c['FR_CP'])
            b.copy(c['FR_B'], c['FR_CP'], c['FR_TMP'])
            self._mod2_celda('FR_CP', 'FR_NEW')
            pars.si('FR_NEW', lambda: self._setc('FR_H1', 1))
            # bit 1 Serif
            b.clear(c['FR_CP'])
            b.copy(c['FR_B'], c['FR_CP'], c['FR_TMP'])
            self._div2_celda('FR_CP')
            self._mod2_celda('FR_CP', 'FR_NEW')
            pars.si('FR_NEW', lambda: self._setc('FR_H2', 1))
            # bit 6 Italic
            b.clear(c['FR_CP'])
            b.copy(c['FR_B'], c['FR_CP'], c['FR_TMP'])
            for _ in range(6):
                self._div2_celda('FR_CP')
            self._mod2_celda('FR_CP', 'FR_NEW')
            pars.si('FR_NEW', lambda: self._setc('FR_KEY', 1))
            # ItalicAngle distinto de 0 -> cursiva
            pars.scan_key_dict('FR_DESC', b'/ItalicAngle', 'FR_POS',
                          'FR_FOUND')
            def ang():
                pars.leer_num_fijo('FR_POS', 'FR_S', 'FR_M', 'FR_OK')
                # ItalicAngle distinto de 0 (signo o magnitud) -> cursiva.
                pars.es_cero('FR_S', 'FR_F1')
                pars.es_cero('FR_M', 'FR_F2')
                pars.no('FR_F1', 'FR_F3')
                pars.no('FR_F2', 'FR_F4')
                pars.o('FR_F3', 'FR_F4', 'FR_F3')
                pars.y('FR_OK', 'FR_F3', 'FR_F3')
                pars.si('FR_F3', lambda: self._setc('FR_KEY', 1))
            pars.si('FR_FOUND', ang)
            # patrones en el nombre BaseFont
            for pat, cell in ((b'Courier', 'FR_H1'), (b'Mono', 'FR_H1'),
                              (b'Consol', 'FR_H1'), (b'Typewriter', 'FR_H1'),
                              (b'Times', 'FR_H2'), (b'Serif', 'FR_H2'),
                              (b'Georgia', 'FR_H2'), (b'Garamond', 'FR_H2'),
                              (b'Cambria', 'FR_H2'), (b'Palatino', 'FR_H2'),
                              (b'Bold', 'FR_LEN'), (b'Italic', 'FR_KEY'),
                              (b'Oblique', 'FR_KEY'),
                              (b'Sans', 'FR_SLOT'), (b'Helv', 'FR_SLOT'),
                              (b'Arial', 'FR_SLOT')):
                self._contiene_en_nombre('FR_POS2', 'FR_CNT', pat, 'FR_NEW')
                pars.si('FR_NEW', lambda cell=cell: self._setc(cell, 1))
            # SansSerif no es Serif
            pars.si('FR_SLOT', lambda: self._setc('FR_H2', 0))
            self._elegir_sustituto()
        pars.si('FR_F1', sustituir)
        # Sin BaseFont ni pistas: Helvetica (sustitución por defecto).
        self._st_eq('FR_STD', 0, 'FR_F1')
        pars.si('FR_F1', lambda: self._st_set('FR_STD', 5))
        for n in ('FR_POS2', 'FR_CNT', 'FR_B', 'FR_CP', 'FR_NEW', 'FR_N',
                  'FR_CH', 'FR_F1', 'FR_F2', 'FR_FOUND', 'FR_OK'):
            b.clear(c[n])

    def _mod2_celda(self, celda_nombre, out_nombre):
        """out = valor % 2 (copia temporal; no toca la celda)."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c[out_nombre])
        b.clear(c['FR_ITER'])
        b.copy(c[celda_nombre], c['FR_ITER'], c['FR_TMP'])
        self._setc('FR_N', 2)
        b.set(c['FR_FLAG'], 1)
        def vuelta():
            b.clear(c['FR_FLAG'])
            pars.menor('FR_ITER', 'FR_N', 'FR_F1')
            def resta():
                b.sub(c['FR_ITER'], 2)
                b.set(c['FR_FLAG'], 1)
            pars.si_cero('FR_F1', resta)
        b.while_(c['FR_FLAG'], vuelta)
        b.copy(c['FR_ITER'], c[out_nombre], c['FR_TMP'])
        for n in ('FR_ITER', 'FR_N', 'FR_FLAG', 'FR_F1'):
            b.clear(c[n])

    def _div2_celda(self, celda_nombre):
        """celda = celda // 2 (coste O(valor))."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c['FR_NEW'])
        b.copy(c[celda_nombre], c['FR_NEW'], c['FR_TMP'])
        b.clear(c['FR_N'])
        self._setc('FR_F2', 2)
        b.set(c['FR_FLAG'], 1)
        def vuelta():
            b.clear(c['FR_FLAG'])
            pars.menor('FR_NEW', 'FR_F2', 'FR_F1')
            def resta():
                b.sub(c['FR_NEW'], 2)
                b.add(c['FR_N'], 1)
                b.set(c['FR_FLAG'], 1)
            pars.si_cero('FR_F1', resta)
        b.while_(c['FR_FLAG'], vuelta)
        b.clear(c[celda_nombre])
        b.copy(c['FR_N'], c[celda_nombre], c['FR_TMP'])
        for n in ('FR_NEW', 'FR_N', 'FR_F2', 'FR_FLAG', 'FR_F1'):
            b.clear(c[n])

    def _elegir_sustituto(self):
        """Elige FR_STD a partir de los indicadores mono/serif/bold/italic."""
        b = self.b
        c = self.c
        pars = self.pars
        def familia(fid_base):
            def pon(variante):
                self._st_set('FR_STD', fid_base + variante + 1)
            pars.celdas_iguales('FR_LEN', 'FR_ZERO', 'FR_F1')  # bold==0
            pars.celdas_iguales('FR_KEY', 'FR_ZERO', 'FR_F2')  # italic==0
            def ni_bold():
                pars.si('FR_F2', lambda: pon(0))
                pars.si_cero('FR_F2', lambda: pon(2))
            pars.si('FR_F1', ni_bold)
            def si_bold():
                pars.si('FR_F2', lambda: pon(1))
                pars.si_cero('FR_F2', lambda: pon(3))
            pars.si_cero('FR_F1', si_bold)
        pars.si('FR_H1', lambda: familia(0))   # mono -> Courier
        pars.celdas_iguales('FR_H1', 'FR_ZERO', 'FR_F1')
        def no_mono():
            pars.si('FR_H2', lambda: familia(8))  # serif -> Times
            pars.celdas_iguales('FR_H2', 'FR_ZERO', 'FR_F2')
            pars.si('FR_F2', lambda: familia(4))  # sans -> Helvetica
        pars.si('FR_F1', no_mono)
        for n in ('FR_H1', 'FR_H2', 'FR_LEN', 'FR_KEY', 'FR_SLOT', 'FR_F1',
                  'FR_F2', 'FR_ZERO'):
            b.clear(c[n])

    def emitir_glifo_estandar(self, tx_w0_s, tx_w0_m, code_addr):
        """Ancho y ascii de respaldo (gid -> bitmap 8x8) para FR_STD."""
        b = self.b
        c = self.c
        pars = self.pars
        self.emitir_ancho_actual(tx_w0_s, tx_w0_m, code_addr)
        b.clear(c['FR_IDX'])
        b.copy(code_addr, c['FR_IDX'], c['FR_TMP'])
        self._dyn_leer(FR_CODE_GID, 'FR_IDX', 'FR_GID')
        b.clear(c['FR_IDX'])
        b.copy(c['FR_GID'], c['FR_IDX'], c['FR_TMP'])
        self._dyn_leer(FR_GID_ASCII, 'FR_IDX', 'FR_ASCII')
        b.clear(c['FR_ZERO'])
        pars.celdas_iguales('FR_ASCII', 'FR_ZERO', 'FR_F1')
        def vacio():
            self._st_set('FR_NO_DRAW', 1)
        pars.si('FR_F1', vacio)
        for n in ('FR_IDX', 'FR_GID', 'FR_F1'):
            b.clear(c[n])

    def _leer_stream_byte_local(self, off_nombre, out_nombre):
        """Alias del lector de byte del stream activo (FR_ST_*)."""
        self._leer_stream_byte(off_nombre, out_nombre)

    def _limpiar_tounicode(self):
        """Vacía la tabla /ToUnicode (256 códigos -> Unicode) en la arena."""
        b = self.b
        c = self.c
        b.clear(c['FR_I'])
        self._setc('FR_REM', 256)
        b.clear(c['FR_VAL'])
        def paso():
            b.clear(c['FR_IDX'])
            b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
            self._dyn_escribir(FR_TOUNI, 'FR_IDX', 'FR_VAL')
            b.add(c['FR_I'], 1)
            b.sub(c['FR_REM'], 1)
        b.while_(c['FR_REM'], paso)
        for n in ('FR_I', 'FR_REM', 'FR_VAL', 'FR_IDX'):
            b.clear(c[n])

    def _match_stream_palabra(self, pos_nombre, palabra, out_nombre):
        """out = 1 si el stream activo tiene `palabra` en offset pos."""
        b = self.b
        c = self.c
        self._setc(out_nombre, 1)
        b.clear(c['FR_NEW'])
        b.copy(c[pos_nombre], c['FR_NEW'], c['FR_TMP'])
        for ch in palabra:
            self.pars.menor('FR_NEW', 'FR_ST_LEN', 'FR_FOUND')
            def mira(ch=ch):
                self._leer_stream_byte_local('FR_NEW', 'FR_CH')
                self.pars.igual('FR_CH', ch, 'FR_F1')
                def sigue():
                    b.add(c['FR_NEW'], 1)
                self.pars.si('FR_F1', sigue)
                self.pars.si_cero('FR_F1', lambda: self._setc(out_nombre, 0))
            self.pars.si('FR_FOUND', mira)
            self.pars.si_cero('FR_FOUND',
                              lambda: self._setc(out_nombre, 0))
        for n in ('FR_NEW', 'FR_CH', 'FR_F1', 'FR_FOUND'):
            b.clear(c[n])

    def _hex_stream(self, pos_nombre, out_val_nombre):
        """Lee <hex> del stream (pos tras '<') y deja out_val; avanza pos."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c[out_val_nombre])
        self._setc('FR_LEN', 0)
        b.set(c['FR_F4'], 1)          # bucle (no lo toca _leer_stream_byte)
        def paso():
            b.clear(c['FR_F4'])
            pars.menor(pos_nombre, 'FR_ST_LEN', 'FR_FOUND')
            def dentro():
                self._leer_stream_byte_local(pos_nombre, 'FR_CH')
                pars.igual('FR_CH', 62, 'FR_F1')  # '>'
                def cierra():
                    b.add(c[pos_nombre], 1)
                    b.clear(c['FR_F4'])
                pars.si('FR_F1', cierra)
                pars.no('FR_F1', 'FR_F2')
                def hex():
                    self._valor_hex('FR_CH', 'FR_NEW')
                    for _k in range(4):
                        b.clear(c['FR_B'])
                        b.copy(c[out_val_nombre], c['FR_B'], c['FR_TMP'])
                        b.move(c['FR_B'], c[out_val_nombre])
                    b.copy(c['FR_NEW'], c[out_val_nombre], c['FR_TMP'])
                    b.add(c['FR_LEN'], 1)
                    b.add(c[pos_nombre], 1)
                    self._setc('FR_TMP2', 8)
                    pars.menor('FR_LEN', 'FR_TMP2', 'FR_F3')
                    pars.si('FR_F3', lambda: b.set(c['FR_F4'], 1))
                pars.si('FR_F2', hex)
            pars.si('FR_FOUND', dentro)
        b.while_(c['FR_F4'], paso)
        for n in ('FR_LEN', 'FR_CH', 'FR_NEW', 'FR_B', 'FR_F4', 'FR_FOUND',
                  'FR_F1', 'FR_F2', 'FR_F3', 'FR_TMP2'):
            b.clear(c[n])

    def _parsear_cmap_texto(self):
        """Analiza beginbfchar/beginbfrange (escalar) del stream activo."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c['FR_I'])
        b.clear(c['FR_SIG'])    # modo: 0 fuera, 1 bfchar, 2 bfrange
        b.clear(c['FR_ACC'])    # nº de token dentro del bloque
        b.clear(c['FR_CORCH'])  # 1 dentro de un array de destinos
        self._setc('FR_REM', 16384)
        b.set(c['FR_ITER'], 1)  # bucle principal (no lo toca _hex_stream)

        def manejar_b():
            self._match_stream_palabra('FR_I', b'beginbfchar', 'FR_TMP3')
            def bfchar():
                self._setc('FR_SIG', 1)
                self._setc('FR_ACC', 0)
                self._add_const('FR_I', 11)
            pars.si('FR_TMP3', bfchar)
            pars.celdas_iguales('FR_TMP3', 'FR_ZERO', 'FR_F1')
            def otro_b():
                self._match_stream_palabra('FR_I', b'beginbfrange',
                                           'FR_TMP3')
                def bfrange():
                    self._setc('FR_SIG', 2)
                    self._setc('FR_ACC', 0)
                    self._add_const('FR_I', 12)
                pars.si('FR_TMP3', bfrange)
                pars.celdas_iguales('FR_TMP3', 'FR_ZERO', 'FR_F2')
                pars.si('FR_F2', lambda: b.add(c['FR_I'], 1))
            pars.si('FR_F1', otro_b)

        def manejar_e():
            self._match_stream_palabra('FR_I', b'endbfchar', 'FR_TMP3')
            def fin1():
                b.clear(c['FR_SIG'])
                b.clear(c['FR_ACC'])
                self._add_const('FR_I', 9)
            pars.si('FR_TMP3', fin1)
            pars.celdas_iguales('FR_TMP3', 'FR_ZERO', 'FR_F1')
            def otro_e():
                self._match_stream_palabra('FR_I', b'endbfrange', 'FR_TMP3')
                def fin2():
                    b.clear(c['FR_SIG'])
                    b.clear(c['FR_ACC'])
                    self._add_const('FR_I', 10)
                pars.si('FR_TMP3', fin2)
                pars.celdas_iguales('FR_TMP3', 'FR_ZERO', 'FR_F2')
                pars.si('FR_F2', lambda: b.add(c['FR_I'], 1))
            pars.si('FR_F1', otro_e)

        def token_char():
            pars.es_cero('FR_ACC', 'FR_F1')
            def src():
                b.clear(c['FR_H1'])
                b.copy(c['FR_CP'], c['FR_H1'], c['FR_TMP'])
                self._setc('FR_ACC', 1)
            pars.si('FR_F1', src)
            def dst():
                b.clear(c['FR_IDX'])
                b.copy(c['FR_H1'], c['FR_IDX'], c['FR_TMP'])
                b.clear(c['FR_VAL'])
                b.copy(c['FR_CP'], c['FR_VAL'], c['FR_TMP'])
                self._setc('FR_TMP2', 256)
                pars.menor('FR_IDX', 'FR_TMP2', 'FR_F1')
                pars.si('FR_F1', lambda: self._dyn_escribir(
                    FR_TOUNI, 'FR_IDX', 'FR_VAL'))
                b.clear(c['FR_ACC'])
            pars.si_cero('FR_F1', dst)

        def token_range():
            b.clear(c['FR_B'])
            b.copy(c['FR_ACC'], c['FR_B'], c['FR_TMP'])
            pars.es_cero('FR_B', 'FR_F1')
            def lo():
                b.clear(c['FR_H1'])
                b.copy(c['FR_CP'], c['FR_H1'], c['FR_TMP'])
                self._setc('FR_ACC', 1)
            pars.si('FR_F1', lo)
            def no_lo():
                self._setc('FR_TMP2', 1)
                pars.celdas_iguales('FR_B', 'FR_TMP2', 'FR_F1')
                def hi():
                    b.clear(c['FR_H2'])
                    b.copy(c['FR_CP'], c['FR_H2'], c['FR_TMP'])
                    self._setc('FR_ACC', 2)
                pars.si('FR_F1', hi)
                pars.si_cero('FR_F1', rango)
            pars.si_cero('FR_F1', no_lo)

        def rango():
            b.clear(c['FR_KEY'])
            b.copy(c['FR_H1'], c['FR_KEY'], c['FR_TMP'])
            b.clear(c['FR_VAL'])
            b.copy(c['FR_CP'], c['FR_VAL'], c['FR_TMP'])
            self._setc('FR_FOUND', 256)
            pars.si('FR_CORCH', lambda: self._setc('FR_FOUND', 1))
            # Un rango al revés no tiene códigos.
            pars.menor('FR_H2', 'FR_KEY', 'FR_F1')
            b.set(c['FR_FLAG'], 1)
            pars.si('FR_F1', lambda: b.clear(c['FR_FLAG']))
            def vuelta():
                pars.menor('FR_H2', 'FR_KEY', 'FR_F1')  # code > hi
                pars.si('FR_F1', lambda: b.clear(c['FR_FLAG']))
                pars.es_cero('FR_FOUND', 'FR_F1')
                pars.si('FR_F1', lambda: b.clear(c['FR_FLAG']))
                def cuerpo():
                    b.clear(c['FR_IDX'])
                    b.copy(c['FR_KEY'], c['FR_IDX'], c['FR_TMP'])
                    self._setc('FR_TMP2', 256)
                    pars.menor('FR_IDX', 'FR_TMP2', 'FR_F1')
                    pars.si('FR_F1', lambda: self._dyn_escribir(
                        FR_TOUNI, 'FR_IDX', 'FR_VAL'))
                    b.add(c['FR_KEY'], 1)
                    b.add(c['FR_VAL'], 1)
                    b.sub(c['FR_FOUND'], 1)
                pars.si('FR_FLAG', cuerpo)
                pars.menor('FR_H2', 'FR_KEY', 'FR_F1')
                pars.no('FR_F1', 'FR_F2')
                pars.es_cero('FR_FOUND', 'FR_F1')
                pars.no('FR_F1', 'FR_F3')
                pars.y('FR_F2', 'FR_F3', 'FR_F1')
                pars.si('FR_F1', lambda: b.set(c['FR_FLAG'], 1))
                pars.si_cero('FR_F1', lambda: b.clear(c['FR_FLAG']))
            b.while_(c['FR_FLAG'], vuelta)
            # Dentro de [ ] cada destino es del código siguiente: lo + 1.
            pars.si_cero('FR_CORCH', lambda: b.clear(c['FR_ACC']))
            pars.si('FR_CORCH', lambda: b.add(c['FR_H1'], 1))

        def manejar_otro():
            pars.igual('FR_CH', 60, 'FR_TMP3')   # '<' (TMP3 no lo tocan los helpers)
            def token():
                b.add(c['FR_I'], 1)
                self._hex_stream('FR_I', 'FR_CP')
                self._setc('FR_TMP2', 1)
                pars.celdas_iguales('FR_SIG', 'FR_TMP2', 'FR_F1')
                pars.si('FR_F1', token_char)
                self._setc('FR_TMP2', 2)
                pars.celdas_iguales('FR_SIG', 'FR_TMP2', 'FR_F1')
                pars.si('FR_F1', token_range)
            pars.si('FR_TMP3', token)
            def suelto():
                pars.igual('FR_CH', 91, 'FR_F1')
                pars.si('FR_F1', lambda: self._setc('FR_CORCH', 1))
                pars.igual('FR_CH', 93, 'FR_F1')
                def cierra():
                    b.clear(c['FR_CORCH'])
                    b.clear(c['FR_ACC'])
                pars.si('FR_F1', cierra)
                b.add(c['FR_I'], 1)
            pars.si_cero('FR_TMP3', suelto)

        def paso():
            b.clear(c['FR_ITER'])
            pars.menor('FR_I', 'FR_ST_LEN', 'FR_F1')
            def dentro():
                self._leer_stream_byte_local('FR_I', 'FR_CH')
                pars.igual('FR_CH', 98, 'FR_F3')   # 'b'
                pars.igual('FR_CH', 101, 'FR_F4')  # 'e'
                pars.si('FR_F3', manejar_b)
                pars.si_cero('FR_F3', lambda: (pars.si('FR_F4', manejar_e),
                                               pars.si_cero('FR_F4',
                                                            manejar_otro)))
            pars.si('FR_F1', dentro)
            b.sub(c['FR_REM'], 1)
            pars.es_cero('FR_REM', 'FR_F1')
            pars.no('FR_F1', 'FR_F2')
            pars.menor('FR_I', 'FR_ST_LEN', 'FR_F1')
            pars.y('FR_F2', 'FR_F1', 'FR_F1')
            pars.si('FR_F1', lambda: b.set(c['FR_ITER'], 1))
        b.while_(c['FR_ITER'], paso)
        for n in ('FR_I', 'FR_SIG', 'FR_ACC', 'FR_REM', 'FR_ITER', 'FR_FLAG',
                  'FR_CH', 'FR_CP', 'FR_H1', 'FR_H2', 'FR_KEY', 'FR_FOUND',
                  'FR_IDX', 'FR_VAL', 'FR_B', 'FR_TMP2', 'FR_TMP3', 'FR_F1',
                  'FR_F2', 'FR_F3', 'FR_F4', 'FR_NEW'):
            b.clear(c[n])

    def _aplicar_tounicode(self):
        """Completa gids/anchuras de códigos sin glifo con /ToUnicode."""
        b = self.b
        c = self.c
        pars = self.pars
        b.clear(c['FR_ZERO'])
        b.clear(c['FR_I'])
        self._setc('FR_REM', 256)
        def paso():
            b.clear(c['FR_IDX'])
            b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
            self._dyn_leer(FR_CODE_GID, 'FR_IDX', 'FR_GID')
            pars.celdas_iguales('FR_GID', 'FR_ZERO', 'FR_F1')
            def sin_gid():
                b.clear(c['FR_IDX'])
                b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
                self._dyn_leer(FR_TOUNI, 'FR_IDX', 'FR_CP')
                pars.celdas_iguales('FR_CP', 'FR_ZERO', 'FR_F2')
                def con_cp():
                    self._gid_uni_cp('FR_CP')
                    pars.celdas_iguales('FR_GID', 'FR_ZERO', 'FR_F3')
                    def con_gid():
                        b.clear(c['FR_IDX'])
                        b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
                        self._dyn_escribir(FR_CODE_GID, 'FR_IDX', 'FR_GID')
                        self._st_eq('FR_HASW', 0, 'FR_F3')
                        def ancho():
                            self._ancho_afm_gid('FR_GID', 'FR_W')
                            b.clear(c['FR_IDX'])
                            b.copy(c['FR_I'], c['FR_IDX'], c['FR_TMP'])
                            self._dyn_escribir(FR_WTAB_LOG, 'FR_IDX', 'FR_W')
                        pars.si('FR_F3', ancho)
                    pars.si_cero('FR_F3', con_gid)
                pars.si_cero('FR_F2', con_cp)
            pars.si('FR_F1', sin_gid)
            b.add(c['FR_I'], 1)
            b.sub(c['FR_REM'], 1)
        b.while_(c['FR_REM'], paso)
        for n in ('FR_I', 'FR_REM', 'FR_IDX', 'FR_GID', 'FR_CP', 'FR_W',
                  'FR_F1', 'FR_F2', 'FR_F3'):
            b.clear(c[n])

    def _parsear_tounicode(self):
        """Lee /ToUnicode (bfchar/bfrange escalares) y completa glifos."""
        pars = self.pars
        b = self.b
        c = self.c
        self._limpiar_tounicode()
        pars.scan_key_dict('FR_OBJ', b'/ToUnicode', 'FR_POS', 'FR_FOUND')
        def hay():
            pars.saltar_ws('FR_POS')
            pars.copiar('FR_POS', 'FR_POS2')
            pars.parsear_ref('FR_POS2', 'FR_N', 'FR_OK2')
            def ref_ok():
                pars.resolver_objeto_off('FR_N', 'FR_FF', 'FR_OK')
                def obj_ok():
                    self._abrir_fontfile('FR_FF')
                    pars.si('FR_ST_OK', self._parsear_cmap_texto)
                pars.si('FR_OK', obj_ok)
            pars.si('FR_OK2', ref_ok)
        pars.si('FR_FOUND', hay)
        self._aplicar_tounicode()
        for n in ('FR_FOUND', 'FR_OK', 'FR_OK2', 'FR_POS', 'FR_POS2', 'FR_N',
                  'FR_FF', 'FR_ST_OK', 'FR_ST_FLT', 'FR_ST_LEN', 'FR_ST_DATA',
                  'FR_ST_CAN', 'FR_ST_POS', 'FR_ST_OFF', 'FR_ST_B', 'FR_ST_ACC'):
            b.clear(c[n])

    def _procesar_no_embebida(self):
        """Rama de fuente no embebida: estándar/sustitución + Encoding."""
        pars = self.pars
        b = self.b
        c = self.c
        # también para los anchos de una incrustada simple sin /Widths
        self._st_eq('FR_ACTIVA', 0, 'FR_F1')
        self._st_eq('FR_HASW', 0, 'FR_F2')
        for tipo in (TIPO_TYPE0, TIPO_TYPE3):
            self._st_eq('FR_TIPO', tipo, 'FR_F3')
            pars.si('FR_F3', lambda: b.clear(c['FR_F2']))
        pars.o('FR_F1', 'FR_F2', 'FR_F1')
        def rama():
            self._procesar_fuente_estandar()
            self._leer_missing_width('FR_DESC')
            self._parsear_encoding()
            self._leer_widths('FR_OBJ')
            self._parsear_differences()
            self._parsear_tounicode()
            self._aplicar_missing()
            if self.contornos_cb is not None:
                import fuentes_contornos_runtime
                self._st_eq('FR_ACTIVA', 0, 'FR_F1')
                pars.si('FR_F1', lambda: fuentes_contornos_runtime
                        .emitir_reserva(b, self))
            b.clear(c['FR_TMP'])
            b.clear(c['FR_TMP2'])
        pars.si('FR_F1', rama)
        b.clear(c['FR_F1'])

    # lo que queda de una fuente leída y no está en tablas (ver fotos.py)
    _SUELTAS_FR = ('FR_FIRST', 'FR_LAST', 'FR_DW', 'FR_DESC', 'FR_KIND', 'FR_FF',
                   'FR_T3_RES') + tuple(
        'FR_FM_%s%s' % (v, c) for v in 'ABCDEF' for c in 'SM')
    _SUELTAS_L = ('UPM', 'NUM_GID', 'NUM_HM', 'LOCA_FMT', 'MP_BASE', 'MP_LEN',
                  'FF_ACT', 'FF_FUENTE', 'WA_SELLO')
    _SUELTAS_PRE = ('CFF_', 'T_', 'T1_', 'ES_', 'FB_', 'FU_', 'SUB_', 'MT_')
    _CUENTAS = ('DIF_N', 'NRANGOS', 'NCIDR', 'NCIDC', 'NND', 'W2_N', 'UNI_N')

    def _sueltas(self):
        import fuentes_bf
        import fuentes_contornos_runtime
        L = fuentes_contornos_runtime.disposicion()
        out = [self.st[n] for n in _ST_ESTATICAS]
        out += [self.c[n] for n in self._SUELTAS_FR]
        out += [self.trt._a(n) for n in self.trt._ESTADO_REINICIO]
        out += [L[n] for n in fuentes_bf._ESCALARES
                if n in self._SUELTAS_L or n.startswith(self._SUELTAS_PRE)]
        out = list(dict.fromkeys(out))
        assert len(out) <= fotos.SUELTAS - fotos.CABEZA, len(out)
        return out

    def _clave_de_foto(self):
        """FO_CLAVE del objeto FR_OBJ.  FO_AUX: es una copia, que en otra
        página estará en otro sitio."""
        pars, b, c = self.pars, self.b, self.c
        from pdfparse import PDF_BASE
        pars.copiar('FR_OBJ', 'FO_CLAVE')
        b.add(c['FO_CLAVE'], 1)
        pars.menor('FR_OBJ', 'LENR', 'FO_T')
        pars.no('FO_T', 'FO_AUX')

        def copia():
            pars.leer_pdf('FR_OBJ', 'FO_T')
            pars.igual('FO_T', 48, 'FO_OK')

            def numerada():
                # delante lleva el flujo de objetos y su puesto (_copiar_a_aux)
                pars.copiar('FR_OBJ', 'FO_POS')
                pars.restar('FO_POS', 'LENR')
                pars.sumar('AUX_B0', 'FO_POS')
                b.sub(c['FO_POS'], 3)
                pars.dyn_leer(PDF_BASE, 'FO_POS', 'FO_CLAVE')
                b.add(c['FO_POS'], 1)
                pars.dyn_leer(PDF_BASE, 'FO_POS', 'FO_T')
                self.fo.pon('FOCL', c['FO_CLAVE'])
                self.fo.pon('FOV', c['FO_T'])
                self.fo.corre('clave_copia')

            def suelta():
                # escrita dentro de otra: solo vale en esta página
                self.fo.pon('FOCL', c['FR_OBJ'])
                self.fo.corre('clave_suelta')
            pars.si_cero('FO_OK', suelta)
            pars.si('FO_OK', numerada)
            self.fo.saca('FOCL', c['FO_CLAVE'])
        pars.si('FO_AUX', copia)

    def _otra_fuente(self):
        """Pone la fuente FR_OBJ (RT_OK): de su foto o, si no hay, leyéndola."""
        pars, b, c, fo = self.pars, self.b, self.c, self.fo
        import fuentes_contornos_runtime as fcr
        L = fcr.disposicion()
        c['FO_LEN'] = L['FB_LEN']
        pars.copiar('RT_OK', 'FO_VALE')
        pars.poner('FO_HAY', 0)
        pars.poner('FO_AUX', 0)

        def mira():
            self._clave_de_foto()
            fo.pon('FOCL', c['FO_CLAVE'])
            fo.pon('FOEP', L['FF_EPOCA'])
            fo.corre('busca')
            fo.saca('FOHAY', c['FO_HAY'])
        pars.si('FO_VALE', mira)
        pars.si_cero('FO_HAY', lambda: fo.corre('hueco'))
        fo.corre('banco')
        fo.saca('FOV', L['WA_BANCO'])

        def esta():
            for celda in self._sueltas():
                fo.corre('toma')
                fo.saca('FOV', celda)
            pars.copiar('FR_OBJ', 'FR_PUESTA')
            b.clear(c['FR_T3_CP_OK'])
            b.clear(c['FR_T3_CP_OFF'])
            pars.si('FO_LEN', lambda: fcr.emitir_duena(b, self))
            self.trt.reiniciar_codigo()
        pars.si('FO_HAY', esta)
        pars.si_cero('FO_HAY', self._leer_fuente)
        pars.no('FO_HAY', 'FO_T')
        pars.y('FO_T', 'FO_VALE', 'FO_OK')

        def guarda():
            for i, n in enumerate(self._CUENTAS):
                fo.pon('FON%d' % i, self.trt._a(n))
            fo.pon('FOEP', L['FF_EPOCA'])
            # una Type3 guarda sitios del fichero
            self._st_eq('FR_TIPO', TIPO_TYPE3, 'FO_T')
            pars.y('FO_T', 'FO_AUX', 'FO_T2')
            fo.corre('para_siempre')
            pars.si('FO_T2', lambda: fo.corre('para_esta_pagina'))
            fo.corre('guarda')
            for celda in self._sueltas():
                fo.pon('FOV', celda)
                fo.corre('deja')
        pars.si('FO_OK', guarda)

    def _objeto_del_nombre(self):
        """_localizar_fuente, con lo que ya se sepa de esta página"""
        pars, b, c, fo = self.pars, self.b, self.c, self.fo
        for d, s in (('FORE', self.st['F_CUR_RES']), ('FONO', c['RT_NHASH']),
                     ('FOLA', c['RT_NLEN'])):
            fo.pon(d, s)
        fo.corre('nombre_busca')
        fo.saca('FOV', c['FR_OBJ'])
        pars.poner('RT_OK', 0)
        pars.poner('RT_KIND', 0)
        pars.copiar('FR_OBJ', 'FO_HAY')
        pars.si('FO_HAY', lambda: pars.poner('RT_OK', 1))

        def busca():
            self._localizar_fuente('FR_OBJ')

            def de_pagina():
                self._st_to(c['FR_OBJ'], 'F_CUR_RES')
                pars.celdas_iguales('FR_OBJ', 'RES_PAGE', 'FO_T')
                b.clear(c['FR_OBJ'])
                pars.si('FO_T', lambda: self._localizar_fuente('FR_OBJ', True))
            pars.si_cero('RT_OK', de_pagina)

            def hallada():
                for d, s in (('FORE', self.st['F_CUR_RES']),
                             ('FONO', c['RT_NHASH']), ('FOLA', c['RT_NLEN']),
                             ('FOV', c['FR_OBJ'])):
                    fo.pon(d, s)
                fo.corre('nombre_guarda')
            pars.si('RT_OK', hallada)
        pars.si_cero('FO_HAY', busca)

    def seleccionar(self, objeto=None):
        """Tf: la fuente que da NAME_HASH; o la del desplazamiento `objeto`"""
        pars = self.pars; b = self.b; c = self.c; st = self.st
        pars._asegurar_celdas('FO_CLAVE', 'FO_AUX', 'FO_T', 'FO_T2', 'FO_OK',
                              'FO_POS', 'FO_HAY', 'FO_VALE', 'FO_YA')
        if objeto is None:
            b.clear(c['RT_NHASH'])
            self._bcopy(c['NAME_HASH'], c['RT_NHASH'])
            b.clear(c['RT_NLEN'])
            self._bcopy(c['NAME_LEN'], c['RT_NLEN'])
            self._objeto_del_nombre()
        else:
            pars.copiar(objeto, 'FR_OBJ')
            pars.poner('RT_OK', 1)
            pars.poner('RT_KIND', 0)
        # la que ya está puesta no se vuelve a leer
        pars.celdas_iguales('FR_OBJ', 'FR_PUESTA', 'FR_F1')
        pars.y('FR_F1', 'RT_OK', 'FR_F2')

        def puesta():
            self.trt.reiniciar_codigo()
            for nombre in ('FR_HI_PEND', 'FR_HI_BYTE', 'FR_NO_DRAW'):
                b.clear(st[nombre])

        pars.copiar('FR_F2', 'FO_YA')
        pars.si('FO_YA', puesta)
        pars.si_cero('FO_YA', self._otra_fuente)
        b.clear(c['RT_OK']); b.clear(c['FR_TMP']); b.clear(c['FR_TMP2'])
        # limpiar residuos parser usados como FLAG/F1.. (por claridad)
        for n in ('FR_FLAG', 'FR_F1', 'FR_F2', 'FR_F3', 'FR_F4', 'FR_OK',
                  'FR_OK2', 'FR_FOUND'):
            b.clear(c[n])

    def _leer_fuente(self):
        """Deja puesta la fuente FR_OBJ, o ninguna si RT_OK es 0."""
        pars = self.pars; b = self.b; c = self.c; st = self.st
        b.clear(c['FR_PUESTA'])
        pars.si('RT_OK', lambda: pars.copiar('FR_OBJ', 'FR_PUESTA'))
        self.trt.reiniciar_estado()
        for nombre in _ST_ESTATICAS:
            b.clear(st[nombre])
        b.set(st['FR_DW'], 1000)
        self._init_bbox()
        if self.contornos_cb is not None:
            import fuentes_contornos_runtime
            for n in ('FU_LISTA', 'FU_RES'):
                b.clear(fuentes_contornos_runtime.disposicion()[n])
        def hay_font():
            self._enc_parsear()
            # subtipo
            pars.scan_key_dict('FR_OBJ', b'/Subtype', 'FR_POS',
                          'FR_FOUND')
            def hay_sub():
                pars.saltar_ws('FR_POS')
                pars.leer_pdf('FR_POS', 'FR_C')
                pars.igual('FR_C', 47, 'FR_F1')
                def barra():
                    b.add(c['FR_POS'], 1)
                    pars.copiar('FR_POS', 'FR_POS2')
                    def prueba(palabra, tipo):
                        pars.copiar('FR_POS2', 'FR_POS')
                        pars.consumir_palabra('FR_POS', palabra, 'FR_OK')
                        def pon():
                            self._st_set('FR_TIPO', tipo)
                            if tipo == TIPO_TYPE0:
                                self.trt._set('ES_TYPE0', 1)
                        pars.si('FR_OK', pon)
                    prueba(b'Type3', TIPO_TYPE3)
                    prueba(b'TrueType', TIPO_TRUETYPE)
                    prueba(b'Type1', TIPO_TYPE1)
                    prueba(b'Type0', TIPO_TYPE0)
                pars.si('FR_F1', barra)
            pars.si('FR_FOUND', hay_sub)
            # ---- Type3
            self._st_eq('FR_TIPO', TIPO_TYPE3, 'FR_F1')
            def type3():
                self._limpiar_tabla()
                self._leer_widths('FR_OBJ', fino=True)
                self._leer_fontmatrix()
                self._leer_bbox_array('FR_OBJ')
                self._leer_t3_res()
                b.clear(c['FR_T3_CP_OK']); b.clear(c['FR_T3_CP_OFF'])
                self._st_set('FR_ACTIVA', 1)
            pars.si('FR_F1', type3)
            # ---- no Type3
            self._st_eq('FR_TIPO', TIPO_TYPE3, 'FR_F1')
            pars.poner('FR_FLAG', 1)
            self._no('FR_F1', 'FR_FLAG')
            def no_type3():
                self._limpiar_tabla()
                pars.copiar('FR_OBJ', 'FR_DESC')
                # Type0: descendiente
                self._st_eq('FR_TIPO', TIPO_TYPE0, 'FR_F1')
                def es_type0():
                    pars.resolver_valor_clave('FR_OBJ', b'/DescendantFonts',
                                              'FR_POS', 'FR_FOUND', None)
                    def hay_df():
                        pars.saltar_ws('FR_POS')
                        pars.leer_pdf('FR_POS', 'FR_C')
                        pars.igual('FR_C', 91, 'FR_F2')
                        def arr():
                            b.add(c['FR_POS'], 1)
                            pars.saltar_ws('FR_POS')
                            self._resolver_ref('FR_POS', 'FR_DESC')
                        pars.si('FR_F2', arr)
                    pars.si('FR_FOUND', hay_df)
                    self._leer_dw('FR_DESC')
                    b.clear(st['FR_DW'])
                    self._bcopy(c['FR_DW'], st['FR_DW'])
                    self.trt._cp('DESC_OBJ', 'FR_DESC')
                pars.si('FR_F1', es_type0)
                # widths: simple las del objeto; Type0 usa DW
                self._st_eq('FR_TIPO', TIPO_TYPE0, 'FR_F1')
                pars.poner('FR_F2', 1)
                self._no('FR_F1', 'FR_F2')
                def simples():
                    self._leer_widths('FR_OBJ')
                pars.si('FR_F2', simples)
                # descriptor
                pars.scan_key_dict('FR_DESC', b'/FontDescriptor',
                              'FR_POS', 'FR_FOUND')
                pars.poner('FR_DESC2', 0)
                def hay_desc():
                    pars.saltar_ws('FR_POS')
                    self._resolver_ref('FR_POS', 'FR_DESC')
                    pars.copiar('FR_OK', 'FR_DESC2')
                pars.si('FR_FOUND', hay_desc)
                # bbox descriptor si hay, si no fuente
                self._init_bbox()
                pars.copiar('FR_DESC2', 'FR_F1')
                def con_desc():
                    self._leer_bbox_array('FR_DESC')
                    # FontFile2 /3 /1
                    self._st_eq('FR_TIPO', TIPO_TYPE0, 'FR_F2')
                    # fuentes simples: buscamos en descriptor tambien Type0
                    pars.poner('FR_OK', 0)   # 1 si ya hay FontFile
                    for clave, kind in ((b'/FontFile2', 2),
                                        (b'/FontFile3', 3),
                                        (b'/FontFile', 1)):
                        pars.scan_key_dict('FR_DESC', clave, 'FR_POS',
                                      'FR_FOUND')
                        def tiene(kind=kind):
                            pars.poner('FR_TMP3', 1)
                            self._no('FR_OK', 'FR_TMP3')
                            def aun():
                                pars.saltar_ws('FR_POS')
                                pars.copiar('FR_POS', 'FR_POS2')
                                self._resolver_ref('FR_POS2', 'FR_FF')
                                def ok():
                                    pars.poner('FR_OK', 1)
                                    pars.poner('FR_KIND', int(kind))
                                pars.si('FR_OK', ok)
                            pars.si('FR_TMP3', aun)
                        pars.si('FR_FOUND', tiene)
                    def con_ff():
                        if self.contornos_cb is not None:
                            # la carga, la caché y FR_ACTIVA son cosa suya
                            self.contornos_cb(self)
                            return
                        self._abrir_fontfile('FR_FF')
                        # activa solo si el stream de fuente se puede leer
                        pars.copiar('FR_ST_OK', 'FR_F1')
                        pars.si('FR_F1', lambda: self._st_set('FR_ACTIVA', 1))
                        # si FontFile2 y stream legible -> head TTF
                        pars.poner('FR_F3', 2)
                        pars.celdas_iguales('FR_KIND', 'FR_F3', 'FR_F4')
                        def es_ttf(): self._leer_ttf_head()
                        pars.si('FR_F4', es_ttf)
                    pars.si('FR_OK', con_ff)
                pars.si('FR_F1', con_desc)
                pars.poner('FR_FLAG', 1)
                self._no('FR_F1', 'FR_FLAG')
                def sin_desc():
                    self._leer_bbox_array('FR_OBJ')
                pars.si('FR_FLAG', sin_desc)
                # fuentes embebidas: MissingWidth fuera de /Widths
                self._leer_missing_width('FR_DESC')
                self._aplicar_missing()
            pars.si('FR_FLAG', no_type3)
            # fuentes no embebidas: estándar AFM / sustitución y Encoding
            self._procesar_no_embebida()
            # code2 Type0
            self._st_eq('FR_TIPO', TIPO_TYPE0, 'FR_F1')
            def code2(): self._st_set('FR_CODE2', 1)
            pars.si('FR_F1', code2)
        pars.si('RT_OK', hay_font)
        # si no hay fuente incrustada activa, dejar tipo/code2 a cero (camino
        # Helvetica/AFM 8x8 intacto)
        self._st_eq('FR_ACTIVA', 0, 'FR_F1')
        def sin_activa():
            b.clear(st['FR_TIPO'])
            b.clear(st['FR_CODE2'])
        pars.si('FR_F1', sin_activa)
        # Hook de texto/CMap/metricas: Type0 siempre queda activo (aunque no
        # haya FontFile) con su CMap y metricas; las simples parsean /Encoding
        # (tambien sin FontFile, para mapear la fuente bitmap o embebida).
        self.trt._cp('HOOK_T', 'ES_TYPE0')
        def es_t0():
            self.trt.seleccionar_type0('FR_OBJ')
            self._st_set('FR_ACTIVA', 1)
            self._st_set('FR_TIPO', TIPO_TYPE0)
            self._st_set('FR_CODE2', 1)
        def es_simple():
            self.trt.seleccionar_simple()
            self.trt.reiniciar_codigo()
        pars.si(self.trt._n('HOOK_T'), es_t0)
        pars.si_cero(self.trt._n('HOOK_T'), es_simple)

    def _resolver_ref(self, pos_nombre, out_off_nombre):
        pars = self.pars; b = self.b; c = self.c
        pars.poner('FR_OK', 0)
        pars.saltar_ws(pos_nombre)
        pars.parsear_ref(pos_nombre, 'FR_N', 'FR_OK2')
        def hay():
            pars.resolver_objeto_off('FR_N', out_off_nombre, 'FR_OK')
        pars.si('FR_OK2', hay)

        def directo():
            # el diccionario puede ir escrito ahí mismo
            pars._asegurar_celdas('RL_C', 'RL_G')
            pars.leer_pdf(pos_nombre, 'RL_C')
            pars.igual('RL_C', 60, 'RL_G')

            def es():
                pars.copiar(pos_nombre, out_off_nombre)
                pars.poner('FR_OK', 1)
            pars.si('RL_G', es)
        pars.si_cero('FR_OK2', directo)

    # ------------------------------------------------------------------
    # ancho del codigo actual
    # ------------------------------------------------------------------
    def emitir_ancho_actual(self, tx_w0_s, tx_w0_m, code_addr):
        """Calcula TX_W0_S/M (Q8.8 de em) y FR_NO_DRAW para el codigo.

        En Type0 usa el CMap/CID ya mapeado y /W,/DW,/W2,/DW2 (y escribe las
        metricas verticales en TXTC_W1Y_*/VX_*/VY_*).  En fuentes simples usa
        /Widths,/FirstChar,/LastChar,/MissingWidth.
        """
        pars = self.pars; b = self.b; c = self.c; st = self.st
        # Type0 = TIPO_TYPE0
        b.clear(c['FR_TMP'])
        self._bcopy(st['FR_TIPO'], c['FR_TMP'])
        pars.poner('FR_TMP2', TIPO_TYPE0)
        pars.celdas_iguales('FR_TMP', 'FR_TMP2', 'FR_F1')
        def fino(milesimas, codigo):
            if self.contornos_cb is not None:
                import fuentes_contornos_runtime as fcr
                fcr.avance_fino(b, milesimas, codigo, fcr.disposicion())

        def type0():
            self.trt.ancho_type0(tx_w0_s, tx_w0_m, code_addr)
            fino(self.trt._a('WMAG'), self.trt._a('WCID'))
        def tabla():
            b.clear(c['FR_IDX']); self._bcopy(code_addr, c['FR_IDX'])
            b.clear(c['FR_W'])
            inflate.leer_dinamico(b, FR_WTAB_LOG, c['FR_IDX'], c['FR_W'],
                                  c['FR_TMP'])
        pars.si('FR_F1', type0)
        pars.poner('FR_F2', 1)
        self._no('FR_F1', 'FR_F2')
        pars.si('FR_F2', tabla)
        # Type0 ya dejo tx_w0_s/m y FR_NO_DRAW en ancho_type0; el bloque
        # comun de /Widths / FontMatrix / NO_DRAW solo aplica al resto.
        self._st_eq('FR_TIPO', TIPO_TYPE0, 'FR_F1')
        def no_type0():
            # ancho Q8.8 de em = W*256/1000 = (W*32)/125 (W en milesimas)
            # (32 por 5 duplicaciones y /125 con restas; cociente <= 256)
            b.clear(c['FR_ACC'])
            b.clear(c['FR_TMP2']); self._bcopy(c['FR_W'], c['FR_TMP2'])
            fino(c['FR_TMP2'], code_addr)
            for _ in range(5):
                b.clear(c['FR_TMP']); self._bcopy(c['FR_TMP2'], c['FR_TMP'])
                b.move(c['FR_TMP'], c['FR_TMP2'])
            pars.poner('FR_TMP3', 125)
            b.set(c['FR_LOOP'], 1)
            def div():
                b.clear(c['FR_LOOP'])
                pars.menor('FR_TMP2', 'FR_TMP3', 'FR_F1')
                pars.poner('FR_F2', 1)
                self._no('FR_F1', 'FR_F2')
                def resta():
                    b.sub(c['FR_TMP2'], 125)
                    b.add(c['FR_ACC'], 1)
                    b.set(c['FR_LOOP'], 1)
                pars.si('FR_F2', resta)
            b.while_(c['FR_LOOP'], div)
            b.clear(tx_w0_s)
            b.clear(tx_w0_m); self._bcopy(c['FR_ACC'], tx_w0_m)
            # NO_DRAW si width==0 o code==0/32
            b.clear(st['FR_NO_DRAW'])
            pars.poner('FR_TMP', 0)
            pars.celdas_iguales('FR_ACC', 'FR_TMP', 'FR_F1')
            self._eq_addr(code_addr, 0, 'FR_F2')
            pars.poner('FR_TMP', 32)
            self._eq_addr(code_addr, 32, 'FR_F3')
            b.clear(c['FR_FLAG'])
            self._bcopy(c['FR_F1'], c['FR_FLAG'])
            self._bcopy(c['FR_F2'], c['FR_FLAG'])
            self._bcopy(c['FR_F3'], c['FR_FLAG'])
            def marca():
                b.set(st['FR_NO_DRAW'], 1)
            b.if_(c['FR_FLAG'], marca)
            b.clear(c['FR_TMP']); b.clear(c['FR_TMP2']); b.clear(c['FR_ACC'])
            b.clear(c['FR_LOOP']); b.clear(c['FR_F1']); b.clear(c['FR_F2'])
            b.clear(c['FR_F3'])
        def tipo3():
            # FR_W queda en unidades del glifo (1/10^8): lo pasa a em quien
            # llama, con /FontMatrix.  Un CharProc se pinta aunque no avance,
            # y también el del código 0 o 32.
            b.clear(st['FR_NO_DRAW'])
            b.clear(tx_w0_s); b.clear(tx_w0_m)
        self._st_eq('FR_TIPO', TIPO_TYPE3, 'FR_F2')
        def simple():
            pars.si_cero('FR_F2', no_type0)
        pars.si('FR_F2', tipo3)
        self._st_eq('FR_TIPO', TIPO_TYPE3, 'FR_F2')
        pars.si_cero('FR_F1', simple)

    def _limpiar_final(self):
        pass
