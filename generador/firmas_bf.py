"""Parser runtime BF de firmas digitales y apariencia generada de firma.

Modulo emisor para Corchete (lector de PDF en Brainfuck puro).  No se
precomputa nada del PDF en Python: el analisis de `/FT /Sig /V` y el resumen
de apariencia ocurren en cinta en tiempo de ejecucion.

Que extrae (`emitir_firmas_actual`), para la anotacion actual que dejo
`anot_runtime.emitir_siguiente` en ACT/TXT:

  - `/FT`: si no es `/Sig` deja `ES_SIG=0` y termina (coste minimo).
  - `/V`: diccionario de firma directo (`<<...>>`) o referencia `N G R`
    resuelta con la xref del parser (`an._resolver`, con el fallback de
    `pdfparse.Parser.buscar_off` para xref streams/ObjStm).
  - `/Filter`, `/SubFilter` (comparacion exacta contra los cinco SubFilter
    ISO: `adbe.pkcs7.detached`, `adbe.pkcs7.sha1`, `adbe.x509.rsa_sha1`,
    `ETSI.CAdES.detached`, `ETSI.RFC3161`).
  - `/ByteRange`: hasta cuatro enteros (magnitud y signo) y comprobacion
    estructural: 4 valores, no negativos, 0, b>0, b<c, d>0 y, si el parser
    conoce `LEN`, c+d == LEN.
  - `/Contents`: presencia y tramo no vacio (no se guarda ni se valida
    criptograficamente; una cadena hex enorme solo se ojea).
  - `/Name`, `/M`, `/Reason`, `/Location`, `/ContactInfo`: hasta 64/32/64/
    64/64 bytes en buffers lineales; de `/M` se quita el prefijo `D:` si lo
    lleva para que la fecha se lea tal cual.
  - `/Reference`: hasta 8 entradas; `/TransformMethod` (`DocMDP`, `FieldMDP`,
    `UR`), `/TransformParams` (`/P` de DocMDP 1..3, `/Action` y `/Fields`
    de FieldMDP, `UR`), y presencia de `/DigestMethod`/`/DigestValue`/`/Data`
    (no se valida ningun resumen).  Deja permiso DocMDP, accion FieldMDP y
    bandera UR.
  - `/Prop_AuthTime` y `/Prop_AuthType` (codigos 1 PIN, 2 Password,
    3 Fingerprint, 4 otro) en celdas.

Apariencia (`emitir_volcar_registro`): construye en `BUF_SUMMARY` un
resumen multilinea (nombre, fecha, motivo, lugar, contacto, subfiltro y
estado estructural; maximo 128 bytes, cortado limpiamente) y lo copia al
registro de `anot_widgets_bf` (`AW_BUF_CONTENTS` + `AW_LEN_CONTENTS`, tope
64 bytes).  `anot_widgets_bf._widget_sig` pinta ese bloque multilinea dentro
de `/Rect` (caja, borde, fondo, `/DA`, `/F` y clip ya existentes).  Si hay
`/AP /N`, el flujo de `lector.py` lo usa antes y no llama aqui.

Celdas y memoria lineal:

  - 63 celdas escalares en los campos ACT 128..190 de `anot_runtime`
    (`ACT_BASE - 128 .. ACT_BASE - 190`, direcciones 78 743..78 681); cada
    nombre queda en `an.c['FS_<NOMBRE>']` y como alias sin prefijo (salvo
    IDX/BIDX, que chocan con celdas propias de anot_runtime).  No se anaden
    celdas a `pars.c` ni se consume `ESTADO_CELDAS`.  anot_runtime solo usa
    los campos ACT 0..107 y `_cargar_actual` solo limpia ACT[0..127].
  - `FIRMA_TXT_CORR = 81 400`, `FIRMA_TXT_BASE = 81 927` (indice 0..511 en
    `base - i`, dialecto `indice.py`): buffers de campos (nombre, fecha,
    motivo, lugar, contacto, subfiltro) y resumen de 128 bytes en
    `BUF_SUMMARY = 320`.  Corredor ocupado 80 887..81 402; datos
    81 416..81 927 (hueco libre 80 859..82 000, antes de ANOT_BR_BASE).

Limites: sin validacion criptografica (PKCS#7/CMS/X.509/TSA/digest), sin
`/SV`, XFA, sellos de documento ni apariencias con `/AP /N` (esas van por
`anot_ap_bf`); no se rota el texto generado con `/Rotate` ni `/MK /R` (el
clip y la visibilidad `/F` si se respetan; la rotacion de pagina la aplica
el lector en su CTM).  `/Reference` con mas de 8 entradas se corta.  El
resumen de apariencia se trunca a 128 bytes (64 al pintar en el widget).
"""

from __future__ import annotations

import anot_runtime as ar
import indice
import texto

# ---------------------------------------------------------------------------
# Disposicion lineal
# ---------------------------------------------------------------------------
FIRMA_BASE = 78_872   # solo informativo; las celdas se reparten en huecos
FIRMA_NCELDAS = 63

_CELDAS = (
    'ES_SIG', 'PRESENTE', 'ERRORES', 'BR_N', 'BR0', 'BR1', 'BR2', 'BR3',
    'BR_NEG', 'BR_OK', 'SUB_CODE', 'SUB_LEN', 'SUB_OK', 'FILTER_OK',
    'NAME_LEN', 'M_LEN', 'REASON_LEN', 'LOC_LEN', 'CONTACT_LEN',
    'REF_COUNT', 'REF_TIPO', 'DOCMDP_P', 'DOCMDP_OK', 'DOCMDP_REF',
    'FIELD_ACCION', 'FIELD_OK', 'FIELD_N', 'FIELD_REF', 'UR_OK',
    'ESTRUCT_OK', 'AUTH_TIME', 'AUTH_TYPE', 'SUMMARY_LEN', 'SUM_I',
    'IDX', 'BIDX', 'BYTE', 'LEN', 'HASH', 'TMPA', 'TMPB', 'TMPC',
    'TMPD', 'TMPE', 'TMPF', 'TMPG', 'TMPH', 'CMP', 'REF_BUDGET',
    'REF_ENTRY', 'REF_OBJ', 'REF_OFF', 'REF_OK', 'OK', 'FIELD_FLAG',
    'DOC_FIELD', 'TIPO_AUX', 'EXTRA', 'V_OFF', 'AUX1', 'AUX2', 'AUX3',
    'AUX4',
)
assert len(_CELDAS) == FIRMA_NCELDAS, len(_CELDAS)
# Celdas escalares en los campos 128..186 de la tabla ACT de anot_runtime
# (ACT_BASE - 128 .. ACT_BASE - 186): anot_runtime solo usa los campos
# 0..107 y solo limpia ACT[0..127] en _cargar_actual, asi que 128..255
# quedan libres; estan pegadas a las celdas AN_*/Z* (78 003..78 341) y
# dentro de la misma tabla ACT (78 616..78 871), con saltos de puntero de
# centenares de celdas en vez de miles.
FIRMA_C = {n: ar.ACT_BASE - (192 + i) for i, n in enumerate(_CELDAS)}
assert min(FIRMA_C.values()) == ar.ACT_BASE - 254
assert max(FIRMA_C.values()) == ar.ACT_BASE - 192
assert min(FIRMA_C.values()) > ar.ACT_CORR - ar.ACT_MAX_IDX - 2

# Buffer lineal en dialecto indice.py (elemento i en BASE - i), en el hueco
# libre 80 860..82 000 (antes del puente ANOT_BR_BASE = 82 000).
FIRMA_TXT_CORR = 81_400
FIRMA_TXT_MAX = 447
FIRMA_TXT_BASE = FIRMA_TXT_CORR + FIRMA_TXT_MAX + 16  # 81 863
assert FIRMA_TXT_BASE - FIRMA_TXT_MAX > FIRMA_TXT_CORR + 2
assert FIRMA_TXT_BASE < 82_000
assert FIRMA_TXT_CORR - FIRMA_TXT_MAX - 2 > 80_858

BUF_NAME = 0       # 64
BUF_M = 64         # 32
BUF_REASON = 96    # 64
BUF_LOC = 160      # 64
BUF_CONTACT = 224  # 64
BUF_SUB = 288      # 32
BUF_SUMMARY = 320  # 128
CAP_NAME = 64
CAP_M = 32
CAP_REASON = 64
CAP_LOC = 64
CAP_CONTACT = 64
CAP_SUB = 32
CAP_SUMMARY = 128
BUF_FIN = BUF_SUMMARY + CAP_SUMMARY
assert BUF_FIN <= FIRMA_TXT_MAX + 1

SUBFILTROS_TABLA = tuple(
    (ar._h8(n), len(n), i + 1) for i, n in enumerate((
        'adbe.pkcs7.detached', 'adbe.pkcs7.sha1',
        'adbe.x509.rsa_sha1', 'ETSI.CAdES.detached',
        'ETSI.RFC3161')))
TRANSFORM_TABLA = tuple((ar._h8(n), len(n), i + 1) for i, n in enumerate(
    ('DocMDP', 'FieldMDP', 'UR')))
ACCION_TABLA = tuple((ar._h8(n), len(n), i + 1) for i, n in enumerate(
    ('All', 'Include', 'Exclude')))
AUTHTYPE_TABLA = tuple((ar._h8(n), len(n), i + 1) for i, n in enumerate(
    ('PIN', 'Password', 'Fingerprint')))


def addr(nombre):
    """Direccion lineal de una celda FS_<nombre> (pruebas/lector)."""
    return FIRMA_C[nombre]


# ---------------------------------------------------------------------------
# Emisor
# ---------------------------------------------------------------------------
class FirmasBF:
    """Emisor BF de firmas sobre una instancia de `AnotRuntime`."""

    def __init__(self, an):
        self.an = an
        self.b = an.b
        self.c = an.c
        for nombre, direccion in FIRMA_C.items():
            an.c['FS_' + nombre] = direccion
            # alias sin prefijo para las llamadas directas a AnotRuntime
            # (IDX/BIDX chocan con celdas propias de anot_runtime: esas
            # siempre se pasan como FS_IDX/FS_BIDX)
            if nombre not in ('IDX', 'BIDX'):
                an.c.setdefault(nombre, direccion)
            # El fallback de AnotRuntime._resolver llama a pdfparse.buscar_off
            # con nombres AN_*; registrar tambien estas celdas en el parser.
            an.p.c.setdefault('AN_' + nombre, direccion)
            an.p.c.setdefault('AN_FS_' + nombre, direccion)

    # -- azucar -----------------------------------------------------------
    def _n(self, nombre):
        return 'FS_' + nombre

    def _c(self, nombre):
        return self.c['FS_' + nombre]

    def _put(self, nombre, valor):
        self.an._put(self._n(nombre), valor)

    def _clear(self, nombre):
        self.an._clear(self._n(nombre))

    def _copy(self, src, dst):
        self.an._copy(self._n(src), self._n(dst))

    def _eq(self, a, b, out):
        self.an._eq(self._n(a), self._n(b), self._n(out))

    def _eqv(self, a, valor, out):
        self.an._eq_val(self._n(a), valor, self._n(out))

    def _lt(self, a, b, out):
        self.an._lt(self._n(a), self._n(b), self._n(out))

    def _if(self, cond, cuerpo):
        self.an._if(self._n(cond), cuerpo)

    def _if_zero(self, cond, cuerpo):
        self.an._if_zero(self._n(cond), cuerpo)

    def _sum(self, src, dst):
        self.an._sum(self._n(src), self._n(dst))

    def _add(self, nombre, k):
        self.b.add(self._c(nombre), k)

    def _add_error(self, bit):
        """Marca un bit de error estructural (mascara OR)."""
        self._add('ERRORES', bit)

    def _sub(self, nombre, k):
        self.b.sub(self._c(nombre), k)

    def _tmp(self, nombre, valor):
        self._put(nombre, valor)

    # -- buffer lineal ----------------------------------------------------
    def _buf_tmp(self, *usados):
        for nombre in ('TMPB', 'TMPC', 'TMPD', 'TMPE'):
            if nombre not in usados:
                return self._c(nombre)
        raise AssertionError('sin temporal libre para el buffer de firma')

    def _buf_put(self, idx_nombre, val_nombre):
        indice.escribir_idx(
            self.b, corredor=FIRMA_TXT_CORR, base=FIRMA_TXT_BASE,
            idx=self._c(idx_nombre), val=self._c(val_nombre),
            tmp=self._buf_tmp(idx_nombre, val_nombre))

    def _buf_get(self, idx_nombre, out_nombre):
        indice.leer_idx(
            self.b, corredor=FIRMA_TXT_CORR, base=FIRMA_TXT_BASE,
            idx=self._c(idx_nombre), out=self._c(out_nombre),
            tmp=self._buf_tmp(idx_nombre, out_nombre))

    # -- TXT -> buffer ----------------------------------------------------
    def _copiar_txt_buf(self, buf_off, len_nombre='LEN'):
        """Copia FS_LEN bytes de TXT[T_SCRATCH] al buffer en buf_off."""
        an = self.an
        b = self.b
        self._put('IDX', 0)
        b.set(self._c('CMP'), 1)
        def paso():
            b.clear(self._c('CMP'))
            self._lt('IDX', len_nombre, 'TMPA')
            def dentro():
                an.leer_texto_byte(ar.T_SCRATCH, self._n('IDX'),
                                   self._n('BYTE'))
                self._copy('IDX', 'BIDX')
                if buf_off:
                    self._add('BIDX', buf_off)
                self._buf_put('BIDX', 'BYTE')
                self._add('IDX', 1)
                b.set(self._c('CMP'), 1)
            self._if('TMPA', dentro)
        b.while_(self._c('CMP'), paso)

    def _leer_texto_clave(self, clave, buf_off, cap, len_nombre):
        an = self.an
        self._put(len_nombre, 0)
        an._buscar_clave(clave, 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def hay():
            an._copy('VALPOS', 'POS')
            an._leer_texto_valor(ar.T_SCRATCH, cap, self._n('LEN'),
                                 self._n('HASH'))
            def copia():
                self._copy('LEN', len_nombre)
                self._copiar_txt_buf(buf_off, 'LEN')
            self._if('LEN', copia)
        self.an._if('FOUND', hay)

    def _mapear_txt(self, tabla, destino):
        """Mapea el nombre recien leido (LEN/HASH) con la tabla hash8."""
        self.an._mapear_codigo(tabla, self._n('LEN'), self._n('HASH'),
                               self._n(destino))

    # -- resumen de apariencia -------------------------------------------
    def _app_byte(self, byte_cell):
        """Añade byte_cell a BUF_SUMMARY si queda sitio (SUM_I<128)."""
        self._put('TMPD', CAP_SUMMARY)
        self._lt('SUM_I', 'TMPD', 'TMPA')
        def hay():
            self._copy('SUM_I', 'BIDX')
            self._add('BIDX', BUF_SUMMARY)
            self._buf_put('BIDX', byte_cell)
            self._add('SUM_I', 1)
        self._if('TMPA', hay)

    def _app_const(self, datos):
        for byte in datos:
            self._put('TMPC', byte)
            self._app_byte('TMPC')

    def _app_buf(self, buf_off, len_nombre):
        an = self.an
        b = self.b
        self._put('IDX', 0)
        b.set(self._c('CMP'), 1)
        def paso():
            b.clear(self._c('CMP'))
            self._lt('IDX', len_nombre, 'TMPA')
            def con_len():
                self._put('TMPD', CAP_SUMMARY)
                self._lt('SUM_I', 'TMPD', 'TMPB')
                def hay_sitio():
                    self._copy('IDX', 'BIDX')
                    if buf_off:
                        self.b.add(self._c('BIDX'), buf_off)
                    self._buf_get('BIDX', 'TMPC')
                    self._copy('SUM_I', 'BIDX')
                    self._add('BIDX', BUF_SUMMARY)
                    self._buf_put('BIDX', 'TMPC')
                    self._add('IDX', 1)
                    self._add('SUM_I', 1)
                    b.set(self._c('CMP'), 1)
                self._if('TMPB', hay_sitio)
            self._if('TMPA', con_len)
        b.while_(self._c('CMP'), paso)

    def _construir_resumen(self):
        self._put('SUM_I', 0)
        self._if('NAME_LEN', lambda: self._app_buf(BUF_NAME, 'NAME_LEN'))
        def sin_nombre():
            self._app_const(b'Firma digital')
        self._if_zero('NAME_LEN', sin_nombre)
        def con_fecha():
            self._app_const(b'\nFecha: ')
            self._app_buf(BUF_M, 'M_LEN')
        self._if('M_LEN', con_fecha)
        def con_motivo():
            self._app_const(b'\nMotivo: ')
            self._app_buf(BUF_REASON, 'REASON_LEN')
        self._if('REASON_LEN', con_motivo)
        def con_lugar():
            self._app_const(b'\nLugar: ')
            self._app_buf(BUF_LOC, 'LOC_LEN')
        self._if('LOC_LEN', con_lugar)
        def con_contacto():
            self._app_const(b'\nContacto: ')
            self._app_buf(BUF_CONTACT, 'CONTACT_LEN')
        self._if('CONTACT_LEN', con_contacto)
        def presente():
            self._app_const(b'\n')
            def con_sub():
                self._app_buf(BUF_SUB, 'SUB_LEN')
                self._app_const(b' - ')
            self._if('SUB_LEN', con_sub)
            self._if('ESTRUCT_OK',
                     lambda: self._app_const(b'estructura ok'))
            self._if_zero('ESTRUCT_OK',
                          lambda: self._app_const(b'estructura incompleta'))
            self._app_const(b' - sin validar')
        def ausente():
            self._app_const(b'\nCampo sin firmar')
        self._if('PRESENTE', presente)
        self._if_zero('PRESENTE', ausente)
        self._copy('SUM_I', 'SUMMARY_LEN')

    def _recortar_fecha(self):
        """Quita prefijo D:/d: de BUF_M si existe (M_LEN -= 2)."""
        b = self.b
        self._put('TMPD', 2)
        self._lt('TMPD', 'M_LEN', 'TMPA')
        def hay_dos():
            self._put('BIDX', BUF_M)
            self._buf_get('BIDX', 'TMPC')
            self._eqv('TMPC', ord('D'), 'TMPA')
            self._eqv('TMPC', ord('d'), 'TMPB')
            self.an._or(self._n('TMPA'), self._n('TMPB'), self._n('TMPA'))
            def es_d():
                self._put('BIDX', BUF_M + 1)
                self._buf_get('BIDX', 'TMPC')
                self._eqv('TMPC', ord(':'), 'TMPA')
                def mover():
                    self._put('IDX', 0)
                    b.set(self._c('CMP'), 1)
                    def paso():
                        b.clear(self._c('CMP'))
                        self._copy('M_LEN', 'TMPD')
                        self._sub('TMPD', 2)
                        self._lt('IDX', 'TMPD', 'TMPA')
                        def dentro():
                            self._copy('IDX', 'BIDX')
                            self._add('BIDX', BUF_M + 2)
                            self._buf_get('BIDX', 'TMPC')
                            self._copy('IDX', 'BIDX')
                            self._add('BIDX', BUF_M)
                            self._buf_put('BIDX', 'TMPC')
                            self._add('IDX', 1)
                            b.set(self._c('CMP'), 1)
                        self._if('TMPA', dentro)
                    b.while_(self._c('CMP'), paso)
                    self._sub('M_LEN', 2)
                self._if('TMPA', mover)
            self._if('TMPA', es_d)
        self._if('TMPA', hay_dos)

    # -- SubFilter --------------------------------------------------------
    def _leer_subfilter(self):
        an = self.an
        self._put('SUB_CODE', 0)
        self._put('SUB_LEN', 0)
        self._put('SUB_OK', 0)
        an._buscar_clave(b'/SubFilter', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def hay():
            an._copy('VALPOS', 'POS')
            an._leer_nombre(ar.T_SCRATCH, 64, self._n('LEN'), self._n('HASH'))
            def con_len():
                # copiar min(LEN, CAP_SUB) a BUF_SUB
                self._put('TMPD', CAP_SUB)
                self._lt('TMPD', 'LEN', 'TMPA')
                def acota():
                    self._put('LEN', CAP_SUB)
                self._if('TMPA', acota)
                self._copy('LEN', 'SUB_LEN')
                self._copiar_txt_buf(BUF_SUB, 'LEN')
                # comparacion exacta con el nombre completo: recargar len/hash
                # El bucle de copia no toca LEN; T_SCRATCH sigue intacto.
                self._mapear_txt(SUBFILTROS_TABLA, 'SUB_CODE')
                self._if('SUB_CODE', lambda: self._put('SUB_OK', 1))
                self._if_zero('SUB_CODE', lambda: self._add_error(2))
            self._if('LEN', con_len)
        an._if('FOUND', hay)
        def sin():
            self._add_error(2)
        an._if_zero('FOUND', sin)

    # -- /Contents (solo presencia/no vacio) ------------------------------
    def _leer_contents(self):
        an = self.an
        b = self.b
        self._put('EXTRA', 0)
        an._buscar_clave(b'/Contents', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def hay():
            an._copy('VALPOS', 'POS')
            an._ws('POS')
            an._read_pos_byte(self._n('BYTE'))
            self._eqv('BYTE', 60, 'TMPA')  # '<' hex
            def hexa():
                self.b.add(self.c['POS'], 1)
                an._ws('POS')
                an._read_pos_byte(self._n('BYTE'))
                self._eqv('BYTE', 62, 'TMPB')  # '>'
                def vacio():
                    self._add_error(4)
                self._if('TMPB', vacio)
                self._if_zero('TMPB', lambda: self._put('EXTRA', 1))
            def literal():
                self.b.add(self.c['POS'], 1)
                an._ws('POS')
                an._read_pos_byte(self._n('BYTE'))
                self._eqv('BYTE', 41, 'TMPB')  # ')'
                def vacio():
                    self._add_error(4)
                self._if('TMPB', vacio)
                self._if_zero('TMPB', lambda: self._put('EXTRA', 1))
            self._if('TMPA', hexa)
            self._if_zero('TMPA', literal)
            self._if_zero('EXTRA', lambda: self._add_error(4))
        an._if('FOUND', hay)
        an._if_zero('FOUND', lambda: self._add_error(4))

    # -- ByteRange --------------------------------------------------------
    def _leer_byte_range(self):
        an = self.an
        b = self.b
        self._put('BR_N', 0)
        self._put('BR_NEG', 0)
        self._put('BR_OK', 0)
        for k in range(4):
            self._put('BR%d' % k, 0)
        an._buscar_clave(b'/ByteRange', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def hay():
            an._copy('VALPOS', 'POS')
            an._ws('POS')
            an._read_pos_byte(self._n('BYTE'))
            self._eqv('BYTE', 91, 'TMPA')  # '['
            def arr():
                self.b.add(self.c['POS'], 1)
                self._put('CMP', 1)
                for k in range(4):
                    self._if('CMP', lambda k=k: self._slot_br(k))
            self._if('TMPA', arr)
        an._if('FOUND', hay)

    def _slot_br(self, k):
        an = self.an
        self._clear('CMP')
        an._ws('POS')
        an._read_pos_byte(self._n('BYTE'))
        self._eqv('BYTE', 93, 'TMPA')  # ']'
        def fin():
            pass
        self._if('TMPA', fin)
        def dentro():
            an._leer_numero(1, 0, self._n('TMPA'), self._n('TMPD'),
                            self._n('TMPC'))
            def ok():
                self._copy('TMPA', 'BR%d' % k)
                def neg():
                    self._put('BR_NEG', 1)
                self._if('TMPD', neg)
                self._add('BR_N', 1)
                # consumir coma opcional
                an._ws('POS')
                an._read_pos_byte(self._n('BYTE'))
                self._eqv('BYTE', 44, 'TMPA')
                self._if('TMPA', lambda: self.b.add(self.c['POS'], 1))
                self._put('CMP', 1)
            self._if('TMPC', ok)
        self._if_zero('TMPA', dentro)

    def _validar_byte_range(self):
        an = self.an
        self._put('BR_OK', 0)
        self._eqv('BR_N', 4, 'TMPA')
        self._put('OK', 0)
        def hay4():
            self._eqv('BR0', 0, 'TMPA')
            def b0():
                self._put('TMPD', 0)
                self._lt('TMPD', 'BR1', 'TMPA')  # b > 0
                def b1():
                    self._lt('BR1', 'BR2', 'TMPA')  # b < c
                    def b2():
                        self._put('TMPD', 0)
                        self._lt('TMPD', 'BR3', 'TMPA')  # d > 0
                        def b3():
                            # si el parser tiene LEN: c+d == LEN
                            p = getattr(self.an, 'p', None)
                            len_cell = getattr(p, 'c', {}).get('LEN') if p is not None else None
                            if len_cell is not None:
                                self._copy('BR2', 'TMPC')
                                self._sum('BR3', 'TMPC')
                                self.b.clear(self._c('TMPD'))
                                self.b.copy(len_cell, self._c('TMPD'),
                                            self.an.c['Z0'])
                                self._put('TMPE', 1)
                                self._eq('TMPC', 'TMPD', 'TMPE')
                                def len_ok():
                                    self._put('OK', 1)
                                self._if('TMPE', len_ok)
                            else:
                                self._put('OK', 1)
                        self._if('TMPA', b3)
                    self._if('TMPA', b2)
                self._if('TMPA', b1)
            self._if('TMPA', b0)
        self._if('TMPA', hay4)
        def error_br():
            self._add_error(1)
        self._if('OK', lambda: self._put('BR_OK', 1))
        self._if_zero('OK', error_br)

    # -- Reference / TransformMethod -------------------------------------
    def _leer_nombre_clave(self, clave):
        an = self.an
        self._put('LEN', 0)
        self._put('HASH', 0)
        an._buscar_clave(clave, 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def hay():
            an._copy('VALPOS', 'POS')
            an._leer_nombre(ar.T_SCRATCH, 64, self._n('LEN'), self._n('HASH'))
        an._if('FOUND', hay)
        return 'FOUND'

    def _parsear_referencia(self):
        """Parsea un diccionario de /Reference (DSTART/DEND puestos)."""
        an = self.an
        an._copy('DSTART', 'REF_ENTRY')
        an._copy('DEND', 'V_OFF')
        self._add('REF_COUNT', 1)
        self._put('REF_TIPO', 0)
        an._copy('DSTART', 'OUTER_S')
        an._copy('DEND', 'OUTER_E')
        self._leer_nombre_clave(b'/TransformMethod')
        def hay_tm():
            self._mapear_txt(TRANSFORM_TABLA, 'REF_TIPO')
        an._if('FOUND', hay_tm)
        an._if_zero('FOUND', lambda: self._add_error(8))

        def con_tipo():
            an._buscar_clave(b'/TransformParams', 'DSTART', 'DEND',
                             'VALPOS', 'FOUND')
            def hay_params():
                an._copy('VALPOS', 'POS')
                an._ws('POS')
                an._read_pos_byte(self._n('BYTE'))
                self._eqv('BYTE', 60, 'TMPA')
                self._put('TMPF', 0)
                def directo():
                    an._copy('VALPOS', 'REF_OFF')
                    self._put('TMPF', 1)
                def por_ref():
                    an._copy('VALPOS', 'POS')
                    an._parsear_ref('POS', 'REF_OBJ', 'TMPF')
                    def okr():
                        an._resolver('REF_OBJ', 'REF_OFF', 'TMPF')
                    self._if('TMPF', okr)
                self._if('TMPA', directo)
                self._if_zero('TMPA', por_ref)
                def con_offset():
                    an._localizar_dict('REF_OFF', 'DSTART', 'DEND', 'OK')
                    def okd():
                        self._parsear_referencia_params()
                    self._if('OK', okd)
                self._if('TMPF', con_offset)
            an._if('FOUND', hay_params)
            an._if_zero('FOUND', lambda: self._add_error(8))
        self._if('REF_TIPO', con_tipo)
        self._if_zero('REF_TIPO', lambda: self._add_error(8))
        an._copy('REF_ENTRY', 'DSTART')
        an._copy('V_OFF', 'DEND')

    def _saltar_token(self):
        """Avanza POS sobre un valor PDF simple (cadena literal/hex/otro)."""
        an = self.an
        b = self.b
        an._ws('POS')
        an._read_pos_byte(self._n('BYTE'))
        self._eqv('BYTE', 40, 'TMPF')  # '('
        def lit():
            self.b.add(self.c['POS'], 1)
            self._put('AUX1', 1)
            def paso():
                b.clear(self._c('AUX1'))
                an._lt_p('POS', 'LEN', 'AUX2')
                def dentro():
                    an._leer('POS', self._n('BYTE'))
                    self.b.add(self.c['POS'], 1)
                    self._eqv('BYTE', 92, 'AUX3')  # '\'
                    def esc():
                        self.b.add(self.c['POS'], 1)
                        self._put('AUX1', 1)
                    self._if('AUX3', esc)
                    self._eqv('BYTE', 41, 'AUX3')  # ')'
                    def cierra():
                        self._put('AUX1', 0)
                    def normal():
                        self._put('AUX1', 1)
                    self._if('AUX3', cierra)
                    self._if_zero('AUX3', normal)
                self._if('AUX2', dentro)
            b.while_(self._c('AUX1'), paso)
        self._if('TMPF', lit)
        def no_lit():
            self._eqv('BYTE', 60, 'TMPF')  # '<'
            def hexa():
                self.b.add(self.c['POS'], 1)
                self._put('AUX1', 1)
                def paso():
                    b.clear(self._c('AUX1'))
                    an._lt_p('POS', 'LEN', 'AUX2')
                    def dentro():
                        an._leer('POS', self._n('BYTE'))
                        self.b.add(self.c['POS'], 1)
                        self._eqv('BYTE', 62, 'AUX3')
                        def cierra():
                            self._put('AUX1', 0)
                        def sigue():
                            self._put('AUX1', 1)
                        self._if('AUX3', cierra)
                        self._if_zero('AUX3', sigue)
                    self._if('AUX2', dentro)
                b.while_(self._c('AUX1'), paso)
            self._if('TMPF', hexa)
            def otro():
                self.b.add(self.c['POS'], 1)
                self._put('AUX1', 1)
                def paso():
                    b.clear(self._c('AUX1'))
                    an._lt_p('POS', 'LEN', 'AUX2')
                    def dentro():
                        an._leer('POS', self._n('BYTE'))
                        an._es_delim_o_ws(self._n('BYTE'), self._n('AUX3'))
                        def delim():
                            pass
                        def sigue():
                            self.b.add(self.c['POS'], 1)
                            self._put('AUX1', 1)
                        self._if_zero('AUX3', sigue)
                    self._if('AUX2', dentro)
                b.while_(self._c('AUX1'), paso)
            self._if_zero('TMPF', otro)
        self._if_zero('TMPF', no_lit)

    def _parsear_referencia_params(self):
        """Parsea /TransformParams segun REF_TIPO (DSTART/DEND = params)."""
        an = self.an
        b = self.b
        # DocMDP
        self._eqv('REF_TIPO', 1, 'TMPA')
        def docmdp():
            self._put('FIELD_FLAG', 0)
            an._buscar_clave(b'/P', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
            def hay():
                an._copy('VALPOS', 'POS')
                an._leer_numero(1, 0, self._n('TMPA'), self._n('TMPD'),
                                self._n('TMPC'))
                def num_ok():
                    # signo == 0
                    self._eqv('TMPD', 0, 'TMPE')
                    def signo_ok():
                        # mag >= 1  (mag < 1 -> invalido)
                        self._put('TMPF', 1)
                        self._lt('TMPA', 'TMPF', 'TMPG')
                        def ge1():
                            # mag <= 3  (3 < mag -> invalido)
                            self._put('TMPF', 3)
                            self._lt('TMPF', 'TMPA', 'TMPG')
                            def le3():
                                self._put('FIELD_FLAG', 1)
                            self._if_zero('TMPG', le3)
                        self._if_zero('TMPG', ge1)
                    self._if('TMPE', signo_ok)
                self._if('TMPC', num_ok)
                def tras_num():
                    # primera referencia DocMDP valida fija /P
                    self._eqv('FIELD_FLAG', 0, 'TMPE')
                    def invalido():
                        self._add_error(16)
                    def valido():
                        self._eqv('DOCMDP_REF', 0, 'TMPF')
                        def primera():
                            self._copy('TMPA', 'DOCMDP_P')
                            self._put('DOCMDP_OK', 1)
                        self._if('TMPF', primera)
                        def duplicada():
                            self._add_error(16)
                        self._if_zero('TMPF', duplicada)
                    self._if('TMPE', invalido)
                    self._if_zero('TMPE', valido)
                self._if('TMPC', tras_num)
                def sin_num():
                    self._add_error(16)
                self._if_zero('TMPC', sin_num)
                self._add('DOCMDP_REF', 1)
            an._if('FOUND', hay)
            def sin_p():
                self._add_error(16)
                self._add('DOCMDP_REF', 1)
            an._if_zero('FOUND', sin_p)
        self._if('TMPA', docmdp)

        # FieldMDP
        self._eqv('REF_TIPO', 2, 'TMPA')
        def fieldmdp():
            self._put('FIELD_FLAG', 0)
            self._put('FIELD_N', 0)
            self._put('TMPG', 0)
            an._buscar_clave(b'/Action', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
            def hay():
                an._copy('VALPOS', 'POS')
                an._leer_nombre(ar.T_SCRATCH, 64, self._n('LEN'),
                                self._n('HASH'))
                self._mapear_txt(ACCION_TABLA, 'TMPG')
                self._copy('TMPG', 'AUX4')
                self._eqv('TMPG', 1, 'TMPE')
                def es_all():
                    self._put('FIELD_FLAG', 1)
                self._if('TMPE', es_all)
                def con_fields():
                    an._buscar_clave(b'/Fields', 'DSTART', 'DEND',
                                     'VALPOS', 'FOUND')
                    def hay_campos():
                        an._copy('VALPOS', 'POS')
                        an._ws('POS')
                        an._read_pos_byte(self._n('BYTE'))
                        self._eqv('BYTE', 91, 'TMPF')
                        def arr():
                            self.b.add(self.c['POS'], 1)
                            self._put('TMPH', 0)
                            b.set(self._c('CMP'), 1)
                            def paso():
                                b.clear(self._c('CMP'))
                                an._ws('POS')
                                an._read_pos_byte(self._n('BYTE'))
                                self._eqv('BYTE', 93, 'TMPA')
                                def fin():
                                    pass
                                self._if('TMPA', fin)
                                def dentro():
                                    self._saltar_token()
                                    self._add('TMPH', 1)
                                    self._put('TMPF', 8)
                                    self._lt('TMPH', 'TMPF', 'TMPG')
                                    def sigue():
                                        b.set(self._c('CMP'), 1)
                                    self._if('TMPG', sigue)
                                self._if_zero('TMPA', dentro)
                            b.while_(self._c('CMP'), paso)
                            self._copy('TMPH', 'FIELD_N')
                            self._put('FIELD_FLAG', 1)
                        self._if('TMPF', arr)
                    an._if('FOUND', hay_campos)
                self._eqv('TMPG', 2, 'TMPE')
                self._eqv('TMPG', 3, 'TMPF')
                an._or(self._n('TMPE'), self._n('TMPF'), self._n('TMPE'))
                self._if('TMPE', con_fields)
            an._if('FOUND', hay)
            self._copy('AUX4', 'TMPG')
            # validacion final
            def validar():
                self._eqv('FIELD_FLAG', 0, 'TMPE')
                def mal():
                    self._add_error(32)
                def bien():
                    self._eqv('FIELD_REF', 0, 'TMPF')
                    def primera():
                        self._eqv('TMPG', 0, 'TMPA')
                        def no_cero():
                            self._copy('TMPG', 'FIELD_ACCION')
                            self._put('FIELD_OK', 1)
                        self._if_zero('TMPA', no_cero)
                    self._if('TMPF', primera)
                    def duplicada():
                        self._add_error(32)
                    self._if_zero('TMPF', duplicada)
                self._if('TMPE', mal)
                self._if_zero('TMPE', bien)
            validar()
            self._add('FIELD_REF', 1)
        self._if('TMPA', fieldmdp)

        # UR
        self._eqv('REF_TIPO', 3, 'TMPA')
        self._if('TMPA', lambda: self._put('UR_OK', 1))

    def _parsear_referencias(self):
        an = self.an
        b = self.b
        self._put('REF_COUNT', 0)
        self._put('REF_TIPO', 0)
        self._put('REF_BUDGET', 0)
        an._buscar_clave(b'/Reference', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def hay():
            an._copy('VALPOS', 'POS')
            an._ws('POS')
            an._read_pos_byte(self._n('BYTE'))
            self._eqv('BYTE', 91, 'TMPA')  # '['
            self._put('REF_BUDGET', 0)
            def directo():
                self.b.add(self.c['POS'], 1)
                self._put('REF_BUDGET', 1)
            def por_ref():
                an._copy('VALPOS', 'POS')
                an._parsear_ref('POS', 'REF_OBJ', 'TMPF')
                def okr():
                    an._resolver('REF_OBJ', 'REF_OFF', 'TMPF')
                    def okoff():
                        an._copy('REF_OFF', 'POS')
                        an._ws('POS')
                        an._read_pos_byte(self._n('BYTE'))
                        self._eqv('BYTE', 91, 'TMPA')
                        def arr():
                            self.b.add(self.c['POS'], 1)
                            self._put('REF_BUDGET', 1)
                        self._if('TMPA', arr)
                    an._if('TMPF', okoff)
                an._if('TMPF', okr)
            self._if('TMPA', directo)
            self._if_zero('TMPA', por_ref)
            # bucle mientras REF_BUDGET != 0
            an._if('REF_BUDGET', self._bucle_referencias)
        an._if('FOUND', hay)

    def _bucle_referencias(self):
        an = self.an
        b = self.b
        b.set(self._c('CMP'), 1)
        def paso():
            b.clear(self._c('CMP'))
            self._put('TMPD', 9)
            self._lt('REF_BUDGET', 'TMPD', 'TMPA')
            def dentro():
                an._ws('POS')
                an._read_pos_byte(self._n('BYTE'))
                self._eqv('BYTE', 93, 'TMPB')  # ']'
                def procesa():
                    self._eqv('BYTE', 60, 'TMPC')  # '<'
                    self._put('TMPF', 0)
                    def dict_directo():
                        an._copy('POS', 'REF_OFF')
                        self._put('TMPF', 1)
                    def otra():
                        an._copy('POS', 'REF_ENTRY')
                        an._parsear_ref('POS', 'REF_OBJ', 'TMPF')
                        def okr():
                            an._resolver('REF_OBJ', 'REF_OFF', 'TMPF')
                        self._if('TMPF', okr)
                    self._if('TMPC', dict_directo)
                    self._if_zero('TMPC', otra)
                    def fallo():
                        an._copy('REF_ENTRY', 'POS')
                        an._skip_token_simple()
                    self._if_zero('TMPF', fallo)
                    def con_offset():
                        an._localizar_dict('REF_OFF', 'DSTART', 'DEND',
                                           'OK')
                        def okd():
                            self._parsear_referencia()
                            an._copy('V_OFF', 'POS')
                        self._if('OK', okd)
                        def fallo2():
                            b.add(self.c['POS'], 1)
                        self._if_zero('OK', fallo2)
                    self._if('TMPF', con_offset)
                    self._add('REF_BUDGET', 1)
                    b.set(self._c('CMP'), 1)
                self._if_zero('TMPB', procesa)
            self._if('TMPA', dentro)
        b.while_(self._c('CMP'), paso)

    def _analizar_dict_firma(self):
        an = self.an
        b = self.b
        an._copy('DSTART', 'OUTER_S')
        an._copy('DEND', 'OUTER_E')
        an._copy('DSTART', 'DOC_FIELD')
        an._copy('DEND', 'TIPO_AUX')
        # /Filter
        an._buscar_clave(b'/Filter', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def filtro():
            an._copy('VALPOS', 'POS')
            an._leer_nombre(ar.T_SCRATCH, 64, self._n('LEN'), self._n('HASH'))
            self._if('LEN', lambda: self._put('FILTER_OK', 1))
        an._if('FOUND', filtro)
        # /SubFilter
        self._leer_subfilter()
        # /Contents
        self._leer_contents()
        # /ByteRange
        self._leer_byte_range()
        self._validar_byte_range()
        # /Name, /M, /Reason, /Location, /ContactInfo
        self._leer_texto_clave(b'/Name', BUF_NAME, CAP_NAME, 'NAME_LEN')
        self._leer_texto_clave(b'/M', BUF_M, CAP_M, 'M_LEN')
        self._recortar_fecha()
        self._leer_texto_clave(b'/Reason', BUF_REASON, CAP_REASON,
                               'REASON_LEN')
        self._leer_texto_clave(b'/Location', BUF_LOC, CAP_LOC, 'LOC_LEN')
        self._leer_texto_clave(b'/ContactInfo', BUF_CONTACT, CAP_CONTACT,
                               'CONTACT_LEN')
        # /Reference
        self._put('DOCMDP_P', 0)
        self._put('DOCMDP_OK', 0)
        self._put('DOCMDP_REF', 0)
        self._put('FIELD_ACCION', 0)
        self._put('FIELD_OK', 0)
        self._put('FIELD_N', 0)
        self._put('FIELD_REF', 0)
        self._put('UR_OK', 0)
        self._parsear_referencias()
        # restaurar el diccionario de firma (el bucle de /Reference lo movio)
        an._copy('DOC_FIELD', 'DSTART')
        an._copy('TIPO_AUX', 'DEND')
        # /Prop_AuthTime, /Prop_AuthType
        an._buscar_clave(b'/Prop_AuthTime', 'DSTART', 'DEND', 'VALPOS',
                         'FOUND')
        def auth_time():
            an._copy('VALPOS', 'POS')
            an._leer_numero(1, 0, self._n('TMPA'), self._n('TMPB'),
                            self._n('TMPC'))
            def ok():
                self._copy('TMPA', 'AUTH_TIME')
            self._if('TMPC', ok)
        an._if('FOUND', auth_time)
        an._buscar_clave(b'/Prop_AuthType', 'DSTART', 'DEND', 'VALPOS',
                         'FOUND')
        def auth_type():
            an._copy('VALPOS', 'POS')
            an._leer_nombre(ar.T_SCRATCH, 64, self._n('LEN'), self._n('HASH'))
            self._put('AUTH_TYPE', 4)
            self._mapear_txt(AUTHTYPE_TABLA, 'TMPG')
            def copia_tipo():
                self._copy('TMPG', 'AUTH_TYPE')
            self._if('TMPG', copia_tipo)
        an._if('FOUND', auth_type)
        # estructura
        self._put('ESTRUCT_OK', 0)
        self._eqv('PRESENTE', 1, 'TMPA')
        def presente():
            self._eqv('ERRORES', 0, 'TMPB')
            def sin_err():
                self._put('ESTRUCT_OK', 1)
            self._if('TMPB', sin_err)
        self._if('TMPA', presente)

    def _cuerpo_firma(self):
        an = self.an
        b = self.b
        # localizar la anotacion actual
        an.leer_campo(ar.A_OFFSET, 'FS_REF_OK')
        self._copy('REF_OK', 'REF_OFF')
        an._localizar_dict('REF_OFF', 'DSTART', 'DEND', 'OK')
        self._if_zero('OK', lambda: None)
        # /V propio o heredado por /Parent (campo -> widget)
        self._put('TMPH', 0)
        b.set(self._c('CMP'), 1)
        def paso_v():
            b.clear(self._c('CMP'))
            an._buscar_clave(b'/V', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
            def con_v():
                self._procesar_valor_v()
            def sin_v_aqui():
                an._buscar_clave(b'/Parent', 'DSTART', 'DEND', 'VALPOS',
                                 'FOUND')
                def con_parent():
                    an._copy('VALPOS', 'POS')
                    an._parsear_ref('POS', 'REF_OBJ', 'REF_OK')
                    def okr():
                        an._resolver('REF_OBJ', 'V_OFF', 'REF_OK')
                        def okoff():
                            an._localizar_dict('V_OFF', 'DSTART', 'DEND',
                                               'OK')
                            def okd():
                                self._add('TMPH', 1)
                                self._put('TMPF', 8)
                                self._lt('TMPH', 'TMPF', 'TMPG')
                                def sigue():
                                    b.set(self._c('CMP'), 1)
                                self._if('TMPG', sigue)
                            self._if('OK', okd)
                        self._if('REF_OK', okoff)
                    self._if('REF_OK', okr)
                an._if('FOUND', con_parent)
            an._if('FOUND', con_v)
            an._if_zero('FOUND', sin_v_aqui)
        b.while_(self._c('CMP'), paso_v)
        # resumen de apariencia una sola vez (haya o no /V)
        self._if_zero('PRESENTE', lambda: self._put('ESTRUCT_OK', 0))
        self._construir_resumen()

    def _procesar_valor_v(self):
        """Valor de /V en VALPOS: dict directo o referencia."""
        an = self.an
        an._copy('VALPOS', 'POS')
        an._ws('POS')
        an._read_pos_byte(self._n('BYTE'))
        self._eqv('BYTE', 60, 'TMPA')  # '<'
        self._put('REF_OK', 0)

        def directo():
            an._copy('VALPOS', 'REF_OFF')
            self._put('REF_OK', 1)

        def por_ref():
            an._copy('VALPOS', 'POS')
            an._parsear_ref('POS', 'REF_OBJ', 'REF_OK')
            def okr():
                an._resolver('REF_OBJ', 'REF_OFF', 'REF_OK')
            self._if('REF_OK', okr)

        self._if('TMPA', directo)
        self._if_zero('TMPA', por_ref)

        def con_dict():
            an._localizar_dict('REF_OFF', 'DSTART', 'DEND', 'OK')
            def okd():
                self._put('PRESENTE', 1)
                self._analizar_dict_firma()
            self._if('OK', okd)

        self._if('REF_OK', con_dict)

    def emitir_firmas_actual(self):
        """Emite BF: analiza la firma de la anotacion actual (ACT/TXT)."""
        an = self.an
        for nombre, valor in (
                ('ES_SIG', 0), ('PRESENTE', 0), ('ERRORES', 0),
                ('BR_N', 0), ('BR_NEG', 0), ('BR_OK', 0), ('BR0', 0),
                ('BR1', 0), ('BR2', 0), ('BR3', 0), ('EXTRA', 0),
                ('SUB_CODE', 0), ('SUB_LEN', 0), ('SUB_OK', 0),
                ('FILTER_OK', 0), ('NAME_LEN', 0), ('M_LEN', 0),
                ('REASON_LEN', 0), ('LOC_LEN', 0), ('CONTACT_LEN', 0),
                ('REF_COUNT', 0), ('REF_TIPO', 0), ('DOCMDP_P', 0),
                ('DOCMDP_OK', 0), ('DOCMDP_REF', 0), ('FIELD_ACCION', 0),
                ('FIELD_OK', 0), ('FIELD_N', 0), ('FIELD_REF', 0),
                ('UR_OK', 0), ('ESTRUCT_OK', 0), ('AUTH_TIME', 0),
                ('AUTH_TYPE', 0), ('SUMMARY_LEN', 0), ('SUM_I', 0),
                ('TMPA', 0), ('TMPB', 0), ('TMPC', 0), ('TMPD', 0),
                ('TMPE', 0), ('TMPF', 0), ('TMPG', 0), ('TMPH', 0),
                ('CMP', 0), ('REF_BUDGET', 0), ('OK', 0)):
            self._put(nombre, valor)
        # /FT == FT_SIG
        an.leer_campo(ar.A_FT, self._n('REF_OK'))
        self._eqv('REF_OK', ar.FT_SIG, 'CMP')
        def es_sig():
            self._put('ES_SIG', 1)
            self._cuerpo_firma()
        self._if('CMP', es_sig)

    # -- volcado al registro de widget -----------------------------------
    def emitir_volcar_registro(self, b, lay):
        """Copia el resumen a AW_LEN_CONTENTS/AW_BUF_CONTENTS del registro."""
        import anot_widgets_bf as aw
        an = self.an
        idx = lay.a_idx
        val = lay.a_val
        tmp = lay.a_tmp
        # n = min(SUMMARY_LEN, 64)
        n = aw.CAPACIDAD[aw.AW_LEN_CONTENTS]
        self._copy('SUMMARY_LEN', 'LEN')
        self._put('TMPD', n)
        self._lt('TMPD', 'LEN', 'TMPA')
        def acota():
            self._put('LEN', n)
        self._if('TMPA', acota)
        # escribir AW_LEN_CONTENTS
        b.clear(idx)
        b.add(idx, aw.AW_LEN_CONTENTS)
        b.clear(val)
        b.clear(tmp)
        b.copy(self._c('LEN'), val, tmp)
        texto.escribir_celda(b, lay.base_regs, idx, val, tmp)
        # bucle de bytes
        self._put('IDX', 0)
        b.set(self._c('CMP'), 1)
        def paso():
            b.clear(self._c('CMP'))
            self._lt('IDX', 'LEN', 'TMPA')
            def dentro():
                self._copy('IDX', 'BIDX')
                self._add('BIDX', BUF_SUMMARY)
                self._buf_get('BIDX', 'TMPB')
                b.clear(idx)
                b.clear(tmp)
                b.copy(self._c('IDX'), idx, tmp)
                b.add(idx, aw.AW_BUF_CONTENTS)
                b.clear(val)
                b.clear(tmp)
                b.copy(self._c('TMPB'), val, tmp)
                texto.escribir_celda(b, lay.base_regs, idx, val, tmp)
                self._add('IDX', 1)
                b.set(self._c('CMP'), 1)
            self._if('TMPA', dentro)
        b.while_(self._c('CMP'), paso)
