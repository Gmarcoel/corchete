"""Decodificacion streaming y reescalado de imagenes grandes en runtime BF.

Lee el flujo de una imagen PDF (/XObject /Image) byte a byte, descomprime el
filtro (sin filtro, Flate, ASCIIHex, RunLength o CCITT para mascaras) y
reescala sobre la marcha al rectangulo destino que la CTM recorta a la pagina:

  - si la imagen minifica en un eje (W > DW) usa media de caja (cada pixel
    destino promedio las muestras fuente de su caja);
  - si amplia o mantiene tamano usa vecino mas cercano al centro;
  - los acumuladores son O(DW) y la salida es un RGB de DW*DH bytes (o una
    mascara empaquetada de ceil(DW/8)*DH bytes) en la arena, no W*H.

La geometria (DW, DH = caja unidad transformada por la CTM y recortada a la
pagina) se calcula en lector.py antes de decodificar.  Al terminar se
escriben los metadatos de la ranura (I_W/H/CS/NCOMP/OFFCUR...) y se llama a
guardar_slot_imagen(): la ranura SKIND=3 pinta el buffer como una imagen RGB
1:1 (o una ImageMask 1 bpc) con el muestreo ya hecho.

Disposicion de cinta (ver pdfparse.py): bloques de la arena de paso 2 por
encima del framebuffer de texto; la cinta de bf2c/interprete se amplia a
32 M de celdas (256 MiB).  No se cargan los pixeles originales en la cinta.
"""

import inflate
import indice
import flate
import ccitt
from pdfparse import (STREAM_BASE, STREAM_SCALARS, STREAM_AUX_MAX,
                      STREAM_ACC_R, STREAM_ACC_G, STREAM_ACC_B, STREAM_ACC_C,
                      STREAM_ROWBUF, STREAM_OUT_BASE, STREAM_OUT_PX,
                      IMG_BASE, PDF_BASE, FLATE_OFF, STREAM_MAX_DIM)

# Misma zona de trabajo CCITT que lector.CCITT_WORK_LOG.
CCITT_WORK_LOG = 600_000

_NOMBRES = [
    'W', 'H', 'DW', 'DH', 'NC', 'CS', 'BPC', 'MASK',
    'INV0', 'INV1', 'INV2', 'INV3', 'PAL_OFF', 'MAXV',
    'BX', 'BY', 'ABOX', 'W2', 'DW2', 'H2', 'DH2', 'PITCH',
    'QX', 'RX', 'ACCX', 'REMX', 'IX',
    'QY', 'RY', 'ACCY', 'REMY', 'IY',
    'IXN', 'NUMX', 'LOX', 'IYN', 'NUMY', 'LOY',
    'DYN', 'DYBASE', 'NEXTROW', 'OUTROWBASE',
    'X', 'Y', 'C', 'DONE', 'ERR', 'EOF', 'USO', 'STOP', 'VALIDO',
    'SAMP_INIT', 'SAMP_REM', 'PAD',
    'BITACC', 'BITCNT', 'RAW', 'V8', 'BIT', 'PREADY', 'DX',
    'PR', 'PG', 'PB',
    'C0', 'C1', 'C2', 'C3',
    'C255', 'C127', 'C128', 'C2K', 'C4K', 'C8K', 'C16K', 'C1K', 'C0K',
    'AN', 'RT0', 'RT1', 'RT2', 'SCRT', 'CMPF', 'NEG',
    'COND', 'BLOOP', 'BT0', 'BT1', 'DIFF', 'EQT', 'FLAG', 'BOOLT',
    'DIDX', 'DVAL', 'DTMP',
    'T0', 'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7',
    'T8', 'T9', 'T10', 'T11', 'T12', 'T13', 'T14', 'T15',
    'DR', 'DQ', 'DC', 'M0', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'M7',
    'SRC_POS', 'SRC_LIM', 'SRC_EOF', 'LOOPC', 'INNER',
    'FILT', 'HIG', 'NIB', 'RUNL', 'RUNB', 'CCVAL',
    'MASK_BYTE', 'MASK_X',
    'BK', 'BCOUNT', 'BLEN', 'BOFF', 'BIDX', 'BBASE',
    'OCOUNT', 'OBASE', 'OOFF', 'OIDX', 'CCLEN', 'CCKVAL', 'TMPCP',
]
assert len(_NOMBRES) <= STREAM_SCALARS, len(_NOMBRES)
S = {n: STREAM_BASE + i for i, n in enumerate(_NOMBRES)}
S_USO = S['USO']
STREAM_OFFSET_BASE = STREAM_OUT_BASE - IMG_BASE


class EmisorStream:
    """Emite el BF de decodificacion streaming para la imagen actual."""

    def __init__(self, b, pars, ic, T, PLT0, PLT1, fx_lt, riszero,
                 risnonzero, guardar_slot_imagen, parsear_ccitt,
                 solo_filtro=None, solo_modo=None):
        self.b = b
        self.pars = pars
        self.ic = ic
        self.T = T
        self.PLT0 = PLT0
        self.PLT1 = PLT1
        self.fx_lt = fx_lt
        self.riszero = riszero
        self.risnonzero = risnonzero
        self.guardar_slot_imagen = guardar_slot_imagen
        self.parsear_ccitt = parsear_ccitt
        # Opciones solo para pruebas focalizadas: restringen las ramas que
        # se emiten (en produccion van todas).
        self.solo_filtro = solo_filtro
        self.solo_modo = solo_modo

    # ------------------------------------------------------------------
    # utilidades BF
    # ------------------------------------------------------------------
    def copia(self, dst, src):
        if dst == src:
            return
        self.b.clear(dst)
        self.b.copy(src, dst, S['TMPCP'])

    def suma(self, dst, src):
        if dst != src:
            self.b.copy(src, dst, S['TMPCP'])

    def resta(self, dst, src):
        indice.resta_rapida(self.b, S['AN'], dst, dst, src,
                            S['RT0'], S['RT1'], S['RT2'])

    def resta_ab(self, dst, a, bb):
        indice.resta_rapida(self.b, S['AN'], dst, a, bb,
                            S['RT0'], S['RT1'], S['RT2'])

    def menor(self, a, c, out):
        indice.menor_rapida(self.b, S['AN'], a, c, out,
                            S['RT0'], S['RT1'], S['RT2'], S['SCRT'])

    def set_const(self, dst, val):
        self.b.clear(dst)
        if val:
            self.b.set(dst, val)

    def si(self, cond, cuerpo):
        b = self.b
        b.clear(S['COND'])
        b.copy(cond, S['COND'], S['TMPCP'])
        b.if_(S['COND'], cuerpo)

    def si_no(self, cond, cuerpo):
        b = self.b
        b.clear(S['NEG'])
        b.set(S['NEG'], 1)
        self.si(cond, lambda: b.clear(S['NEG']))
        b.if_(S['NEG'], cuerpo)

    def igual_const(self, a, val, out):
        b = self.b
        b.clear(S['DIFF'])
        b.copy(a, S['DIFF'], S['TMPCP'])
        b.sub(S['DIFF'], val)
        b.clear(S['EQT'])
        b.is_zero(S['DIFF'], out, S['EQT'], S['SCRT'])

    def igual_celda(self, a, c, out):
        b = self.b
        self.resta_ab(S['DIFF'], a, c)
        b.clear(S['EQT'])
        b.is_zero(S['DIFF'], out, S['EQT'], S['SCRT'])

    def si_igual(self, a, val, cuerpo):
        self.igual_const(a, val, S['CMPF'])
        self.si(S['CMPF'], cuerpo)

    def si_distinto(self, a, val, cuerpo):
        self.igual_const(a, val, S['CMPF'])
        self.si_no(S['CMPF'], cuerpo)

    def y_(self, a, c, out):
        b = self.b
        b.clear(S['BT0'])
        b.copy(a, S['BT0'], S['TMPCP'])
        b.clear(out)
        b.clear(S['BLOOP'])
        b.copy(c, S['BLOOP'], S['TMPCP'])
        def cuerpo():
            b.copy(S['BT0'], out, S['TMPCP'])
            b.sub(S['BLOOP'], 1)
        b.while_(S['BLOOP'], cuerpo)

    def o_(self, a, c, out):
        b = self.b
        b.clear(out)
        b.copy(a, out, S['TMPCP'])
        b.copy(c, out, S['TMPCP'])
        self.menor(S['C0K'], out, S['CMPF'])
        def uno():
            b.clear(out)
            b.add(out, 1)
        self.si(S['CMPF'], uno)

    def doble(self, dst, tmp=None):
        b = self.b
        t = S['T15'] if tmp is None else tmp
        b.clear(t)
        b.copy(dst, t, S['TMPCP'])
        b.clear(dst)
        b.copy(t, dst, S['TMPCP'])
        b.copy(t, dst, S['TMPCP'])

    def leer_din(self, base, idx, out):
        b = self.b
        b.clear(S['DTMP'])
        inflate.leer_dinamico(b, base, idx, out, S['DTMP'])

    def escribir_din(self, base, idx, val):
        b = self.b
        b.clear(S['DTMP'])
        inflate.escribir_dinamico(b, base, idx, val, S['DTMP'])

    def triple(self, src, dst):
        b = self.b
        b.clear(dst)
        b.copy(src, dst, S['TMPCP'])
        b.copy(src, dst, S['TMPCP'])
        b.copy(src, dst, S['TMPCP'])

    def mul_var(self, a, bcell, out):
        b = self.b
        b.clear(out)
        b.clear(S['LOOPC'])
        b.copy(bcell, S['LOOPC'], S['TMPCP'])
        def cuerpo():
            b.copy(a, out, S['TMPCP'])
            b.sub(S['LOOPC'], 1)
        b.while_(S['LOOPC'], cuerpo)

    def mul_const_loop(self, src, k, out):
        b = self.b
        b.clear(out)
        b.clear(S['LOOPC'])
        b.copy(src, S['LOOPC'], S['TMPCP'])
        def cuerpo():
            b.add(out, k)
            b.sub(S['LOOPC'], 1)
        b.while_(S['LOOPC'], cuerpo)

    def dividir_largo(self, num, den, q, rem):
        b = self.b
        self.copia(rem, num)
        b.clear(q)
        b.clear(S['FLAG'])
        b.set(S['FLAG'], 1)
        def paso():
            b.clear(S['FLAG'])
            self.menor(rem, den, S['CMPF'])
            def resta():
                self.resta(rem, den)
                b.add(q, 1)
                b.set(S['FLAG'], 1)
            self.si_no(S['CMPF'], resta)
        b.while_(S['FLAG'], paso)

    def dividir255(self, total, cuenta, out):
        b = self.b
        self.igual_const(cuenta, 0, S['CMPF'])
        self.si(S['CMPF'], lambda: b.clear(out))
        self.si_no(S['CMPF'], lambda: self._dividir255_no0(total, cuenta, out))

    def _dividir255_no0(self, total, cuenta, out):
        b = self.b
        M = [S['M%d' % i] for i in range(8)]
        self.copia(M[0], cuenta)
        for i in range(1, 8):
            self.copia(M[i], M[i - 1])
            self.doble(M[i])
        self.copia(S['DR'], total)
        b.clear(S['DQ'])
        for i in range(7, -1, -1):
            self.menor(S['DR'], M[i], S['CMPF'])
            def resta(i=i):
                self.resta(S['DR'], M[i])
                b.add(S['DQ'], 1 << i)
            self.si_no(S['CMPF'], resta)
        self.copia(out, S['DQ'])

    def inv_si(self, val, invflag, out):
        b = self.b
        self.copia(out, val)
        def invierte():
            self.resta_ab(out, S['C255'], val)
        self.si(invflag, invierte)

    def cond_activo(self, out):
        b = self.b
        b.clear(S['BOOLT'])
        b.set(S['BOOLT'], 1)
        for celda in (S['DONE'], S['ERR'], S['STOP'], S['SRC_EOF']):
            self.igual_const(celda, 0, S['CMPF'])
            self.si_no(S['CMPF'], lambda: b.clear(S['BOOLT']))
        if out != S['BOOLT']:
            self.copia(out, S['BOOLT'])

    def sigue_flag(self):
        self.cond_activo(S['CMPF'])
        self.si(S['CMPF'], lambda: self.b.set(S['FLAG'], 1))

    # ------------------------------------------------------------------
    # geometria y estado inicial
    # ------------------------------------------------------------------
    def preparar_estado(self, PX0, PX1, PY0, PY1):
        b = self.b
        ic = self.ic
        for n in _NOMBRES:
            b.clear(S[n])
        self.set_const(S['C255'], 255)
        self.set_const(S['C127'], 127)
        self.set_const(S['C128'], 128)
        self.set_const(S['C1K'], 1)
        self.set_const(S['C2K'], 2)
        self.set_const(S['C4K'], 4)
        self.set_const(S['C8K'], 8)
        self.set_const(S['C16K'], 16)
        self.copia(S['W'], ic('I_W'))
        self.copia(S['H'], ic('I_H'))
        self.copia(S['NC'], ic('I_NCOMP'))
        self.copia(S['CS'], ic('I_CS'))
        self.copia(S['BPC'], ic('I_BPC'))
        self.copia(S['MASK'], ic('I_MASK'))
        for i in range(4):
            self.copia(S['INV%d' % i], ic('I_INV%d' % i))
        self.copia(S['PAL_OFF'], ic('I_CURSOR'))
        self.resta_ab(S['DW'], PX1, PX0)
        self.resta_ab(S['DH'], PY1, PY0)
        ok = S['VALIDO']
        b.clear(ok)
        b.add(ok, 1)
        def anula():
            b.clear(ok)
        for celda in (S['W'], S['H']):
            self.igual_const(celda, 0, S['CMPF'])
            self.si(S['CMPF'], anula)
            self.set_const(S['T15'], STREAM_MAX_DIM)
            self.menor(S['T15'], celda, S['CMPF'])
            self.si(S['CMPF'], anula)
        for celda in (S['DW'], S['DH']):
            self.igual_const(celda, 0, S['CMPF'])
            self.si(S['CMPF'], anula)
            self.set_const(S['T15'], STREAM_AUX_MAX - 1)
            self.menor(S['T15'], celda, S['CMPF'])
            self.si(S['CMPF'], anula)
        self.mul_var(S['DW'], S['DH'], S['T14'])
        self.set_const(S['T15'], STREAM_OUT_PX)
        self.menor(S['T15'], S['T14'], S['CMPF'])
        self.si(S['CMPF'], anula)
        self.si(S['USO'], anula)
        # BPC valido (1,2,4,8) se comprueba en init y deriva ok
        self.menor(S['DW'], S['W'], S['CMPF'])
        self.si(S['CMPF'], lambda: (b.clear(S['BX']), b.set(S['BX'], 1)))
        self.menor(S['DH'], S['H'], S['CMPF'])
        self.si(S['CMPF'], lambda: (b.clear(S['BY']), b.set(S['BY'], 1)))
        self.o_(S['BX'], S['BY'], S['ABOX'])
        self.si(S['MASK'],
                lambda: self._init_mask(ok))
        self.si_no(S['MASK'],
                   lambda: self._init_color(ok))

    def _init_color(self, ok):
        b = self.b
        ic = self.ic
        for bv, mv in ((1, 1), (2, 3), (4, 15), (8, 255)):
            self.igual_const(S['BPC'], bv, S['CMPF'])
            self.si(S['CMPF'], lambda mv=mv: self.set_const(S['MAXV'], mv))
        self.igual_const(S['MAXV'], 0, S['CMPF'])
        self.si(S['CMPF'], lambda: b.clear(ok))
        for src, dst in ((S['W'], S['W2']), (S['DW'], S['DW2']),
                         (S['H'], S['H2']), (S['DH'], S['DH2'])):
            self.copia(dst, src)
            self.doble(dst)
        self.triple(S['DW'], S['PITCH'])
        self.mul_var(S['W'], S['NC'], S['SAMP_INIT'])
        self.si(S['BX'], lambda: self.dividir_largo(
            S['W'], S['DW'], S['QX'], S['RX']))
        self.si(S['BY'], lambda: self.dividir_largo(
            S['H'], S['DH'], S['QY'], S['RY']))
        self.si(S['ABOX'], self._limpiar_acumuladores)
        self.si(S['BY'], self._preparar_bucket_y)
        b.clear(S['IY'])
        b.clear(S['OUTROWBASE'])
        b.clear(S['IYN'])
        self.copia(S['NUMY'], S['H'])
        b.clear(S['LOY'])
        b.clear(S['NEXTROW'])
        self._iniciar_fila()

    def _init_mask(self, ok):
        b = self.b
        self.igual_const(S['BPC'], 1, S['CMPF'])
        self.si_no(S['CMPF'], lambda: b.clear(ok))
        for src, dst in ((S['W'], S['W2']), (S['DW'], S['DW2']),
                         (S['H'], S['H2']), (S['DH'], S['DH2'])):
            self.copia(dst, src)
            self.doble(dst)
        # QX = rowbytes fuente; QY = rowbytes destino
        self.copia(S['T14'], S['W'])
        b.add(S['T14'], 7)
        self.set_const(S['T15'], 8)
        self.dividir_largo(S['T14'], S['T15'], S['QX'], S['RX'])
        self.copia(S['T14'], S['DW'])
        b.add(S['T14'], 7)
        self.dividir_largo(S['T14'], S['T15'], S['QY'], S['RY'])
        b.clear(S['IYN'])
        self.copia(S['NUMY'], S['H'])
        b.clear(S['LOY'])
        b.clear(S['NEXTROW'])
        b.clear(S['DYBASE'])
        b.clear(S['DYN'])
        b.clear(S['MASK_BYTE'])

    def _limpiar_acumuladores(self):
        b = self.b
        self.copia(S['T0'], S['DW'])
        b.clear(S['T1'])
        def paso():
            for base in (STREAM_ACC_R, STREAM_ACC_G, STREAM_ACC_B,
                         STREAM_ACC_C):
                self.escribir_din(base, S['T1'], S['C0K'])
            b.add(S['T1'], 1)
            b.sub(S['T0'], 1)
        b.while_(S['T0'], paso)

    def _preparar_bucket_y(self):
        b = self.b
        self.suma(S['ACCY'], S['RY'])
        self.menor(S['ACCY'], S['DH'], S['CMPF'])
        def extra():
            self.resta(S['ACCY'], S['DH'])
            self.copia(S['REMY'], S['QY'])
            b.add(S['REMY'], 1)
        def normal():
            self.copia(S['REMY'], S['QY'])
        self.si(S['CMPF'], normal)
        self.si_no(S['CMPF'], extra)

    def _reset_nearest_x(self):
        b = self.b
        b.clear(S['IXN'])
        self.copia(S['NUMX'], S['W'])
        b.clear(S['LOX'])

    def _iniciar_fila(self):
        b = self.b
        self.si(S['BX'], lambda: (b.clear(S['IX']), b.clear(S['REMX']),
                                  b.clear(S['ACCX'])))
        self.si_no(S['BX'], self._reset_nearest_x)
        def y_near():
            self.copia(S['DYBASE'], S['NEXTROW'])
            b.clear(S['DYN'])
            b.clear(S['T0'])
            b.copy(S['LOY'], S['T0'], S['TMPCP'])
            b.copy(S['DH2'], S['T0'], S['TMPCP'])
            b.clear(S['FLAG'])
            b.set(S['FLAG'], 1)
            def vuelta():
                b.clear(S['FLAG'])
                self.menor(S['IYN'], S['DH'], S['CMPF'])
                self.si(S['CMPF'], self._paso_rango_y)
            b.while_(S['FLAG'], vuelta)
            b.clear(S['T1'])
            b.copy(S['DYN'], S['T1'], S['TMPCP'])
            def avanza():
                b.copy(S['PITCH'], S['NEXTROW'], S['TMPCP'])
                b.sub(S['T1'], 1)
            b.while_(S['T1'], avanza)
            b.copy(S['DH2'], S['LOY'], S['TMPCP'])
        self.si_no(S['BY'], y_near)

    def _paso_rango_y(self):
        b = self.b
        self.copia(S['T1'], S['LOY'])
        b.copy(S['DH2'], S['T1'], S['TMPCP'])
        self.menor(S['NUMY'], S['T1'], S['CMPF'])
        def dentro():
            b.add(S['IYN'], 1)
            b.copy(S['H2'], S['NUMY'], S['TMPCP'])
            b.add(S['DYN'], 1)
            b.set(S['FLAG'], 1)
        def fuera():
            b.clear(S['FLAG'])
        self.si(S['CMPF'], dentro)
        self.si_no(S['CMPF'], fuera)

    def _paso_rango_y_mask(self):
        b = self.b
        self.copia(S['T1'], S['LOY'])
        b.copy(S['DH2'], S['T1'], S['TMPCP'])
        self.menor(S['NUMY'], S['T1'], S['CMPF'])
        def dentro():
            b.add(S['IYN'], 1)
            b.copy(S['H2'], S['NUMY'], S['TMPCP'])
            b.add(S['DYN'], 1)
            b.set(S['FLAG'], 1)
        def fuera():
            b.clear(S['FLAG'])
        self.si(S['CMPF'], dentro)
        self.si_no(S['CMPF'], fuera)

    def _preparar_bucket_x(self):
        b = self.b
        self.igual_const(S['REMX'], 0, S['CMPF'])
        def calcula():
            self.suma(S['ACCX'], S['RX'])
            self.menor(S['ACCX'], S['DW'], S['CMPF'])
            def extra():
                self.resta(S['ACCX'], S['DW'])
                self.copia(S['REMX'], S['QX'])
                b.add(S['REMX'], 1)
            def normal():
                self.copia(S['REMX'], S['QX'])
            self.si(S['CMPF'], normal)
            self.si_no(S['CMPF'], extra)
        self.si(S['CMPF'], calcula)

    # ------------------------------------------------------------------
    # salida de color
    # ------------------------------------------------------------------
    def _acumular(self, dx, rc, gc, bc):
        b = self.b
        for base, col in ((STREAM_ACC_R, rc), (STREAM_ACC_G, gc),
                          (STREAM_ACC_B, bc)):
            self.leer_din(base, dx, S['T0'])
            b.copy(col, S['T0'], S['TMPCP'])
            self.escribir_din(base, dx, S['T0'])
        self.leer_din(STREAM_ACC_C, dx, S['T0'])
        b.add(S['T0'], 1)
        self.escribir_din(STREAM_ACC_C, dx, S['T0'])

    def _colocar_dx(self, dx, rc, gc, bc):
        def acumula():
            self._acumular(dx, rc, gc, bc)
        def directo():
            self._escribir_directo(dx, rc, gc, bc)
        self.si(S['ABOX'], acumula)
        self.si_no(S['ABOX'], directo)

    def _escribir_directo(self, dx, rc, gc, bc):
        b = self.b
        self.triple(dx, S['OOFF'])
        self.copia(S['OBASE'], S['DYBASE'])
        self.copia(S['OCOUNT'], S['DYN'])
        def fila():
            b.clear(S['OIDX'])
            b.copy(S['OBASE'], S['OIDX'], S['TMPCP'])
            b.copy(S['OOFF'], S['OIDX'], S['TMPCP'])
            self.escribir_din(STREAM_OUT_BASE, S['OIDX'], rc)
            b.add(S['OIDX'], 1)
            self.escribir_din(STREAM_OUT_BASE, S['OIDX'], gc)
            b.add(S['OIDX'], 1)
            self.escribir_din(STREAM_OUT_BASE, S['OIDX'], bc)
            b.copy(S['PITCH'], S['OBASE'], S['TMPCP'])
            b.sub(S['OCOUNT'], 1)
        b.while_(S['OCOUNT'], fila)

    def _pixel_completo(self):
        b = self.b
        self.si(S['BX'], self._preparar_bucket_x)
        b.clear(S['FLAG'])
        b.set(S['FLAG'], 1)
        def vuelta():
            b.clear(S['FLAG'])
            b.clear(S['T13'])
            def prep_box():
                self.copia(S['DX'], S['IX'])
                b.set(S['T13'], 1)
                b.set(S['FLAG'], 1)
            def prep_near():
                self.menor(S['IXN'], S['DW'], S['CMPF'])
                def candidato():
                    self.copia(S['T0'], S['LOX'])
                    b.copy(S['DW2'], S['T0'], S['TMPCP'])
                    self.menor(S['NUMX'], S['T0'], S['CMPF'])
                    def si_cabe():
                        self.copia(S['DX'], S['IXN'])
                        b.set(S['T13'], 1)
                        b.set(S['FLAG'], 1)
                    self.si(S['CMPF'], si_cabe)
                self.si(S['CMPF'], candidato)
            self.si(S['BX'], prep_box)
            self.si_no(S['BX'], prep_near)
            def coloca():
                self._colocar_dx(S['DX'], S['PR'], S['PG'], S['PB'])
                def upd_box():
                    b.sub(S['REMX'], 1)
                    self.igual_const(S['REMX'], 0, S['CMPF'])
                    self.si(S['CMPF'], lambda: b.add(S['IX'], 1))
                    b.clear(S['FLAG'])
                def upd_near():
                    b.add(S['IXN'], 1)
                    b.copy(S['W2'], S['NUMX'], S['TMPCP'])
                self.si(S['BX'], upd_box)
                self.si_no(S['BX'], upd_near)
            self.si(S['T13'], coloca)
        b.while_(S['FLAG'], vuelta)
        def near_fin():
            b.copy(S['DW2'], S['LOX'], S['TMPCP'])
        self.si_no(S['BX'], near_fin)
        b.add(S['X'], 1)
        self.resta_ab(S['DIFF'], S['X'], S['W'])
        b.clear(S['EQT'])
        b.is_zero(S['DIFF'], S['CMPF'], S['EQT'], S['SCRT'])
        self.si(S['CMPF'], self._fin_fila_color)

    def _fin_fila_color(self):
        b = self.b
        b.clear(S['X'])
        def by_box():
            b.sub(S['REMY'], 1)
            self.igual_const(S['REMY'], 0, S['CMPF'])
            def cierra():
                self._finalizar_ybox()
                b.add(S['IY'], 1)
                self.menor(S['IY'], S['DH'], S['CMPF'])
                self.si(S['CMPF'], self._preparar_bucket_y)
            self.si(S['CMPF'], cierra)
        def by_near():
            self.si(S['BX'], self._finalizar_rowbox)
        self.si(S['BY'], by_box)
        self.si_no(S['BY'], by_near)
        b.add(S['Y'], 1)
        self.resta_ab(S['DIFF'], S['Y'], S['H'])
        b.clear(S['EQT'])
        b.is_zero(S['DIFF'], S['CMPF'], S['EQT'], S['SCRT'])
        def completo():
            b.clear(S['DONE'])
            b.set(S['DONE'], 1)
            # bpc<8: el resto del byte es relleno de fila
            self.igual_const(S['BPC'], 8, S['T14'])
            def pad():
                b.clear(S['PAD'])
                b.set(S['PAD'], 1)
            self.si_no(S['T14'], pad)
        def sigue():
            self.igual_const(S['BPC'], 8, S['T14'])
            def pad():
                b.clear(S['PAD'])
                b.set(S['PAD'], 1)
            self.si_no(S['T14'], pad)
            self.copia(S['SAMP_REM'], S['SAMP_INIT'])
            self._iniciar_fila()
        self.si(S['CMPF'], completo)
        self.si_no(S['CMPF'], sigue)

    def _finalizar_ybox(self):
        b = self.b
        b.clear(S['T1'])
        b.clear(S['T2'])
        self.copia(S['T3'], S['DW'])
        def paso():
            self.leer_din(STREAM_ACC_C, S['T1'], S['DC'])
            self.leer_din(STREAM_ACC_R, S['T1'], S['T4'])
            self.leer_din(STREAM_ACC_G, S['T1'], S['T5'])
            self.leer_din(STREAM_ACC_B, S['T1'], S['T6'])
            self.dividir255(S['T4'], S['DC'], S['T7'])
            self.dividir255(S['T5'], S['DC'], S['T8'])
            self.dividir255(S['T6'], S['DC'], S['T9'])
            b.clear(S['OIDX'])
            b.copy(S['OUTROWBASE'], S['OIDX'], S['TMPCP'])
            b.copy(S['T2'], S['OIDX'], S['TMPCP'])
            self.escribir_din(STREAM_OUT_BASE, S['OIDX'], S['T7'])
            b.add(S['OIDX'], 1)
            self.escribir_din(STREAM_OUT_BASE, S['OIDX'], S['T8'])
            b.add(S['OIDX'], 1)
            self.escribir_din(STREAM_OUT_BASE, S['OIDX'], S['T9'])
            for base in (STREAM_ACC_R, STREAM_ACC_G, STREAM_ACC_B,
                         STREAM_ACC_C):
                self.escribir_din(base, S['T1'], S['C0K'])
            b.add(S['T1'], 1)
            b.add(S['T2'], 3)
            b.sub(S['T3'], 1)
        b.while_(S['T3'], paso)
        b.copy(S['PITCH'], S['OUTROWBASE'], S['TMPCP'])

    def _finalizar_rowbox(self):
        b = self.b
        b.clear(S['T1'])
        b.clear(S['T2'])
        self.copia(S['T3'], S['DW'])
        def paso():
            self.leer_din(STREAM_ACC_C, S['T1'], S['DC'])
            self.leer_din(STREAM_ACC_R, S['T1'], S['T4'])
            self.leer_din(STREAM_ACC_G, S['T1'], S['T5'])
            self.leer_din(STREAM_ACC_B, S['T1'], S['T6'])
            self.dividir255(S['T4'], S['DC'], S['T7'])
            self.dividir255(S['T5'], S['DC'], S['T8'])
            self.dividir255(S['T6'], S['DC'], S['T9'])
            b.clear(S['OOFF'])
            b.copy(S['T2'], S['OOFF'], S['TMPCP'])
            self.escribir_din(STREAM_ROWBUF, S['OOFF'], S['T7'])
            b.add(S['OOFF'], 1)
            self.escribir_din(STREAM_ROWBUF, S['OOFF'], S['T8'])
            b.add(S['OOFF'], 1)
            self.escribir_din(STREAM_ROWBUF, S['OOFF'], S['T9'])
            for base in (STREAM_ACC_R, STREAM_ACC_G, STREAM_ACC_B,
                         STREAM_ACC_C):
                self.escribir_din(base, S['T1'], S['C0K'])
            b.add(S['T1'], 1)
            b.add(S['T2'], 3)
            b.sub(S['T3'], 1)
        b.while_(S['T3'], paso)
        self.copia(S['OBASE'], S['DYBASE'])
        self.copia(S['OCOUNT'], S['DYN'])
        def fila():
            self.copia(S['T3'], S['PITCH'])
            b.clear(S['T1'])
            def byte():
                self.leer_din(STREAM_ROWBUF, S['T1'], S['T7'])
                b.clear(S['OIDX'])
                b.copy(S['OBASE'], S['OIDX'], S['TMPCP'])
                b.copy(S['T1'], S['OIDX'], S['TMPCP'])
                self.escribir_din(STREAM_OUT_BASE, S['OIDX'], S['T7'])
                b.add(S['T1'], 1)
                b.sub(S['T3'], 1)
            b.while_(S['T3'], byte)
            b.copy(S['PITCH'], S['OBASE'], S['TMPCP'])
            b.sub(S['OCOUNT'], 1)
        b.while_(S['OCOUNT'], fila)

    # ------------------------------------------------------------------
    # muestras de color
    # ------------------------------------------------------------------
    def _sink_color_byte(self, val_cell):
        b = self.b
        self.copia(S['T10'], val_cell)
        def ocho():
            self.copia(S['V8'], S['T10'])
            self.copia(S['RAW'], S['T10'])
            b.sub(S['SAMP_REM'], 1)
            self._procesar_muestra()
        def empaquetado():
            b.clear(S['PAD'])
            b.clear(S['BCOUNT'])
            b.set(S['BCOUNT'], 8)
            def vuelta():
                self.igual_const(S['PAD'], 0, S['CMPF'])
                def sin_pad():
                    self.igual_const(S['SAMP_REM'], 0, S['CMPF'])
                    self.si_no(S['CMPF'], self._bit_color)
                self.si(S['CMPF'], sin_pad)
                b.sub(S['BCOUNT'], 1)
            b.while_(S['BCOUNT'], vuelta)
        self.si_igual(S['BPC'], 8, ocho)
        self.si_distinto(S['BPC'], 8, empaquetado)

    def _bit_color(self):
        b = self.b
        self.menor(S['C127'], S['T10'], S['CMPF'])
        b.clear(S['T13'])
        def uno():
            b.sub(S['T10'], 128)
            b.set(S['T13'], 1)
        self.si(S['CMPF'], uno)
        self.doble(S['T10'])
        self.doble(S['BITACC'])
        b.copy(S['T13'], S['BITACC'], S['TMPCP'])
        b.add(S['BITCNT'], 1)
        self.igual_celda(S['BITCNT'], S['BPC'], S['CMPF'])
        def completa():
            self.copia(S['RAW'], S['BITACC'])
            b.clear(S['BITACC'])
            b.clear(S['BITCNT'])
            for bv in (1, 2, 4, 8):
                self.igual_const(S['BPC'], bv, S['CMPF'])
                def escala(bv=bv):
                    if bv == 8:
                        self.copia(S['V8'], S['RAW'])
                    elif bv == 1:
                        b.clear(S['V8'])
                        self.igual_const(S['RAW'], 0, S['CMPF'])
                        self.si_no(S['CMPF'],
                                   lambda: self.set_const(S['V8'], 255))
                    else:
                        self.mul_const_loop(S['RAW'],
                                            85 if bv == 2 else 17,
                                            S['V8'])
                self.si(S['CMPF'], escala)
            b.sub(S['SAMP_REM'], 1)
            self._procesar_muestra()
        self.si(S['CMPF'], completa)

    def _procesar_muestra(self):
        b = self.b
        b.clear(S['PREADY'])
        self.si_igual(S['CS'], 1, self._muestra_gray)
        self.si_igual(S['CS'], 2, self._muestra_rgb)
        self.si_igual(S['CS'], 3, self._muestra_cmyk)
        self.si_igual(S['CS'], 4, self._muestra_indexed)
        self.si(S['PREADY'], self._pixel_completo)

    def _muestra_gray(self):
        b = self.b
        self.inv_si(S['V8'], S['INV0'], S['PR'])
        self.copia(S['PG'], S['PR'])
        self.copia(S['PB'], S['PR'])
        b.set(S['PREADY'], 1)

    def _muestra_rgb(self):
        b = self.b
        self.copia(S['T13'], S['C'])
        for ci, dst, inv in ((0, S['PR'], S['INV0']),
                             (1, S['PG'], S['INV1']),
                             (2, S['PB'], S['INV2'])):
            def rama(dst=dst, inv=inv):
                self.inv_si(S['V8'], inv, dst)
            self.si_igual(S['T13'], ci, rama)
        def ultimo():
            b.clear(S['C'])
            b.set(S['PREADY'], 1)
        self.si_igual(S['T13'], 2, ultimo)
        self.si_distinto(S['T13'], 2, lambda: b.add(S['C'], 1))

    def _muestra_cmyk(self):
        b = self.b
        self.copia(S['T13'], S['C'])
        for ci, dst, inv in ((0, S['C0'], S['INV0']),
                             (1, S['C1'], S['INV1']),
                             (2, S['C2'], S['INV2']),
                             (3, S['C3'], S['INV3'])):
            def rama(dst=dst, inv=inv):
                self.inv_si(S['V8'], inv, dst)
            self.si_igual(S['T13'], ci, rama)
        def ultimo():
            b.clear(S['C'])
            self._cmyk_a_rgb()
            b.set(S['PREADY'], 1)
        self.si_igual(S['T13'], 3, ultimo)
        self.si_distinto(S['T13'], 3, lambda: b.add(S['C'], 1))

    def _cmyk_a_rgb(self):
        b = self.b
        for src, dst in ((S['C0'], S['PR']), (S['C1'], S['PG']),
                         (S['C2'], S['PB'])):
            self.resta_ab(S['T0'], S['C255'], src)
            self.resta_ab(S['T1'], S['C255'], S['C3'])
            self.mul_var(S['T0'], S['T1'], S['T2'])
            b.add(S['T2'], 127)
            self.set_const(S['T3'], 255)
            self.dividir255(S['T2'], S['T3'], dst)

    def _muestra_indexed(self):
        b = self.b
        self.copia(S['T0'], S['RAW'])
        def invierte():
            self.resta_ab(S['T0'], S['MAXV'], S['RAW'])
        self.si(S['INV0'], invierte)
        self.menor(self.ic('I_HIVAL'), S['T0'], S['CMPF'])
        self.si(S['CMPF'], lambda: self.copia(S['T0'], self.ic('I_HIVAL')))
        self.triple(S['T0'], S['T1'])
        b.copy(S['PAL_OFF'], S['T1'], S['TMPCP'])
        self.leer_din(IMG_BASE, S['T1'], S['PR'])
        b.add(S['T1'], 1)
        self.leer_din(IMG_BASE, S['T1'], S['PG'])
        b.add(S['T1'], 1)
        self.leer_din(IMG_BASE, S['T1'], S['PB'])
        b.set(S['PREADY'], 1)

    # ------------------------------------------------------------------
    # mascara (1 bpc empaquetada -> miniatura empaquetada DW x DH)
    # ------------------------------------------------------------------
    def _sink_mask_byte(self, val_cell):
        b = self.b
        self.copia(S['T10'], val_cell)
        self.igual_const(S['MASK_BYTE'], 0, S['CMPF'])
        self.si(S['CMPF'], self._iniciar_fila_mask)
        self.copia(S['T8'], S['MASK_BYTE'])
        for _ in range(3):
            self.doble(S['T8'])
        self.copia(S['T12'], S['T8'])
        b.clear(S['BCOUNT'])
        b.set(S['BCOUNT'], 8)
        def vuelta():
            self.menor(S['C127'], S['T10'], S['CMPF'])
            b.clear(S['T13'])
            def bit_uno():
                b.sub(S['T10'], 128)
                b.set(S['T13'], 1)
            self.si(S['CMPF'], bit_uno)
            self.menor(S['T12'], S['W'], S['CMPF'])
            def con_x():
                self.menor(S['C0K'], S['DYN'], S['CMPF'])
                def tiene():
                    self._mask_bit_destino(S['T13'])
                self.si(S['CMPF'], tiene)
            self.si(S['CMPF'], con_x)
            self.doble(S['T10'])
            b.add(S['T12'], 1)
            b.sub(S['BCOUNT'], 1)
        b.while_(S['BCOUNT'], vuelta)
        b.add(S['MASK_BYTE'], 1)
        self.resta_ab(S['DIFF'], S['MASK_BYTE'], S['QX'])
        b.clear(S['EQT'])
        b.is_zero(S['DIFF'], S['CMPF'], S['EQT'], S['SCRT'])
        def fin():
            self._fin_fila_mask()
            b.clear(S['MASK_BYTE'])
        self.si(S['CMPF'], fin)

    def _mask_bit_destino(self, bitcell):
        b = self.b
        b.clear(S['FLAG'])
        b.set(S['FLAG'], 1)
        def vuelta():
            b.clear(S['FLAG'])
            self.menor(S['IXN'], S['DW'], S['CMPF'])
            def candidato():
                self.copia(S['T0'], S['LOX'])
                b.copy(S['DW2'], S['T0'], S['TMPCP'])
                self.menor(S['NUMX'], S['T0'], S['CMPF'])
                def escribe():
                    self.escribir_din(STREAM_ACC_R, S['IXN'], bitcell)
                    b.add(S['IXN'], 1)
                    b.copy(S['W2'], S['NUMX'], S['TMPCP'])
                    b.set(S['FLAG'], 1)
                self.si(S['CMPF'], escribe)
            self.si(S['CMPF'], candidato)
        b.while_(S['FLAG'], vuelta)
        b.copy(S['DW2'], S['LOX'], S['TMPCP'])

    def _iniciar_fila_mask(self):
        b = self.b
        self.copia(S['DYBASE'], S['NEXTROW'])
        b.clear(S['DYN'])
        b.clear(S['FLAG'])
        b.set(S['FLAG'], 1)
        def vuelta():
            b.clear(S['FLAG'])
            self.menor(S['IYN'], S['DH'], S['CMPF'])
            self.si(S['CMPF'], self._paso_rango_y_mask)
        b.while_(S['FLAG'], vuelta)
        b.clear(S['T1'])
        b.copy(S['DYN'], S['T1'], S['TMPCP'])
        def avanza():
            b.copy(S['QY'], S['NEXTROW'], S['TMPCP'])
            b.sub(S['T1'], 1)
        b.while_(S['T1'], avanza)
        b.copy(S['DH2'], S['LOY'], S['TMPCP'])
        b.clear(S['IXN'])
        self.copia(S['NUMX'], S['W'])
        b.clear(S['LOX'])
        b.clear(S['MASK_X'])

    def _fin_fila_mask(self):
        b = self.b
        self.menor(S['C0K'], S['DYN'], S['CMPF'])
        def tiene():
            # empaquetar MASKPIX[0..DW-1] -> MASKPACK[0..QY-1]
            b.clear(S['T1'])
            self.copia(S['T3'], S['QY'])
            def fila_pack():
                # T4 = T1*8
                self.copia(S['T4'], S['T1'])
                for _ in range(3):
                    self.doble(S['T4'])
                b.clear(S['T2'])  # byte empaquetado
                for k in range(8):
                    self.copia(S['T5'], S['T4'])
                    if k:
                        b.add(S['T5'], k)
                    self.menor(S['T5'], S['DW'], S['CMPF'])
                    def con_bit():
                        self.leer_din(STREAM_ACC_R, S['T5'], S['T6'])
                        self.doble(S['T2'])
                        b.copy(S['T6'], S['T2'], S['TMPCP'])
                    def sin_bit():
                        self.doble(S['T2'])
                    self.si(S['CMPF'], con_bit)
                    self.si_no(S['CMPF'], sin_bit)
                self.escribir_din(STREAM_ACC_G, S['T1'], S['T2'])
                b.add(S['T1'], 1)
                b.sub(S['T3'], 1)
            b.while_(S['T3'], fila_pack)
            # copiar MASKPACK a DYN filas destino
            self.copia(S['OBASE'], S['DYBASE'])
            self.copia(S['OCOUNT'], S['DYN'])
            def copia_fila():
                self.copia(S['T3'], S['QY'])
                b.clear(S['T1'])
                def byte():
                    self.leer_din(STREAM_ACC_G, S['T1'], S['T7'])
                    b.clear(S['OIDX'])
                    b.copy(S['OBASE'], S['OIDX'], S['TMPCP'])
                    b.copy(S['T1'], S['OIDX'], S['TMPCP'])
                    self.escribir_din(STREAM_OUT_BASE, S['OIDX'], S['T7'])
                    b.add(S['T1'], 1)
                    b.sub(S['T3'], 1)
                b.while_(S['T3'], byte)
                b.copy(S['QY'], S['OBASE'], S['TMPCP'])
                b.sub(S['OCOUNT'], 1)
            b.while_(S['OCOUNT'], copia_fila)
        self.si(S['CMPF'], tiene)
        b.add(S['Y'], 1)
        self.resta_ab(S['DIFF'], S['Y'], S['H'])
        b.clear(S['EQT'])
        b.is_zero(S['DIFF'], S['CMPF'], S['EQT'], S['SCRT'])
        self.si(S['CMPF'], lambda: (b.clear(S['DONE']), b.set(S['DONE'], 1)))

    # ------------------------------------------------------------------
    # fuente y filtros
    # ------------------------------------------------------------------
    def _preparar_fuente(self):
        b = self.b
        pars = self.pars
        def clasico():
            self.copia(S['SRC_POS'], self.ic('I_DPOS'))
            self.copia(S['SRC_LIM'], pars.c['LEN'])
        def rango():
            pars._preparar_lectura_rango('I_DPOS')
        if pars.rango is None:
            clasico()
        else:
            pars._si_addr(pars.rango, rango)
            pars._si_cero_addr(pars.rango, clasico)
        b.clear(S['SRC_EOF'])

    def _leer_byte_fuente(self, out):
        b = self.b
        pars = self.pars
        b.clear(S['SRC_EOF'])
        def clasico():
            self.menor(S['SRC_POS'], S['SRC_LIM'], S['CMPF'])
            def hay():
                self.leer_din(PDF_BASE, S['SRC_POS'], out)
                b.sub(out, 1)
                b.add(S['SRC_POS'], 1)
            def falta():
                b.clear(out)
                b.set(S['SRC_EOF'], 1)
            self.si(S['CMPF'], hay)
            self.si_no(S['CMPF'], falta)
        def rango():
            pars._emitir_byte_rango(b, out, None)
            self.si(pars.c['RS_EOF'],
                    lambda: (b.clear(out), b.set(S['SRC_EOF'], 1)))
        if pars.rango is None:
            clasico()
        else:
            pars._si_addr(pars.rango, rango)
            pars._si_cero_addr(pars.rango, clasico)

    def _corta_flate(self, C):
        b = self.b
        b.clear(C['ACTIVO'])
        b.clear(C['EMIT_CONT'])
        b.clear(C['FASE_SIG'])

    def _sink_tipos(self, val_cell):
        modo = self.solo_modo
        if modo != 'mask': 
            self.si_no(S['MASK'], lambda: self._sink_color_byte(val_cell))
        if modo != 'color':
            self.si(S['MASK'], lambda: self._sink_mask_byte(val_cell))

    def _sink_byte(self, val_cell, flate_C=None):
        if flate_C is not None:
            def procesa():
                self._sink_tipos(val_cell)
                def corta():
                    self._corta_flate(flate_C)
                self.si(S['DONE'], corta)
                self.si(S['ERR'], corta)
            self.igual_const(S['DONE'], 0, S['CMPF'])
            ok = S['T14']; self.b.clear(ok); self.b.copy(S['CMPF'], ok, S['TMPCP'])
            self.igual_const(S['ERR'], 0, S['CMPF'])
            self.y_(ok, S['CMPF'], ok)
            self.si(ok, procesa)
        else:
            self._sink_tipos(val_cell)

    def _decodificar(self):
        b = self.b
        pars = self.pars
        ic = self.ic
        self.copia(S['FILT'], ic('I_FILT'))
        self._preparar_fuente()
        b.clear(S['DONE']); b.clear(S['ERR']); b.clear(S['STOP'])

        def bucle_simple():
            b.clear(S['FLAG']); b.set(S['FLAG'], 1)
            def vuelta():
                b.clear(S['FLAG'])
                self.cond_activo(S['CMPF'])
                def activo():
                    self._leer_byte_fuente(S['T10'])
                    def con_byte():
                        self._sink_byte(S['T10'])
                        self.sigue_flag()
                    self.si_no(S['SRC_EOF'], con_byte)
                self.si(S['CMPF'], activo)
            b.while_(S['FLAG'], vuelta)

        def filtro_asciihex():
            b.clear(S['HIG']); b.clear(S['NIB'])
            b.clear(S['FLAG']); b.set(S['FLAG'], 1)
            def vuelta():
                b.clear(S['FLAG'])
                self.cond_activo(S['CMPF'])
                def activo():
                    self._leer_byte_fuente(S['T10'])
                    def con_byte():
                        self.igual_const(S['T10'], 62, S['CMPF'])  # '>'
                        def fin_eod():
                            def flush_imp():
                                self._asciihex_impar()
                            self.igual_const(S['HIG'], 1, S['T13'])
                            self.si(S['T13'], flush_imp)
                            b.clear(S['STOP']); b.set(S['STOP'], 1)
                        self.si(S['CMPF'], fin_eod)
                        self.si_no(S['CMPF'], self._asciihex_byte)
                        self.sigue_flag()
                    self.si_no(S['SRC_EOF'], con_byte)
                self.si(S['CMPF'], activo)
            b.while_(S['FLAG'], vuelta)

        def filtro_runlength():
            b.clear(S['FLAG']); b.set(S['FLAG'], 1)
            def vuelta():
                b.clear(S['FLAG'])
                self.cond_activo(S['CMPF'])
                def activo():
                    self._leer_byte_fuente(S['T10'])
                    def con_byte():
                        self.igual_const(S['T10'], 128, S['CMPF'])
                        self.si(S['CMPF'],
                                lambda: (b.clear(S['STOP']),
                                         b.set(S['STOP'], 1)))
                        def no_eod():
                            self.menor(S['T10'], S['C128'], S['CMPF'])
                            self.si(S['CMPF'], self._runlength_literales)
                            self.si_no(S['CMPF'], self._runlength_repite)
                            self.sigue_flag()
                        self.si_no(S['CMPF'], no_eod)
                    self.si_no(S['SRC_EOF'], con_byte)
                self.si(S['CMPF'], activo)
            b.while_(S['FLAG'], vuelta)

        def filtro_flate():
            def lector(bb, C, out):
                self._leer_byte_fuente(out)
                def aborta():
                    b.clear(C['ACTIVO'])
                    b.clear(C['EMIT_CONT'])
                    b.clear(C['FASE_SIG'])
                self.si(S['SRC_EOF'], aborta)
            def consumidor(bb, C):
                self._sink_byte(C['BYTE'], flate_C=C)
            flate.emitir_flate(b, buffer=False, consumir=consumidor,
                               base_fis=FLATE_OFF, entrada_leer=lector,
                               max_entrada=(1 << 44))

        def filtro_ccitt():
            self._preparar_ccitt()
            def sink_cc(bb, val):
                self._sink_byte(val)
            def emite():
                Ccc = ccitt.emitir_ccitt_runtime(
                    b, work=CCITT_WORK_LOG, cap=ccitt.CAP_RUNTIME,
                    max_columns=ccitt.MAX_COLUMNAS_RUNTIME,
                    src_base=PDF_BASE, src_off=S['CCKVAL'],
                    src_len=S['CCLEN'], dst_base=IMG_BASE,
                    dst_off=S['C0K'], out_len=S['T14'],
                    cols=ic('I_CCCOLS'), rows=ic('I_CCROWS'),
                    kneg=ic('I_CCKN'), kzero=ic('I_CCK0'),
                    kpos=ic('I_CCKP'), black_is1=ic('I_CCBIS1'),
                    encoded_byte_align=ic('I_CCEBA'),
                    end_of_line=ic('I_CCEOL'), src_menos_uno=True,
                    sink=sink_cc)
                self.si(Ccc['ERR'], lambda: b.set(S['ERR'], 1))
            self.si(S['CCVAL'], emite)

        if self.solo_filtro is None or 0 in self.solo_filtro:
            self.si_igual(S['FILT'], 0, bucle_simple)
        if self.solo_filtro is None or 1 in self.solo_filtro:
            self.si_igual(S['FILT'], 1, filtro_flate)
        if self.solo_filtro is None or 2 in self.solo_filtro:
            self.si_igual(S['FILT'], 2, filtro_asciihex)
        if self.solo_filtro is None or 4 in self.solo_filtro:
            self.si_igual(S['FILT'], 4, filtro_runlength)
        if self.solo_filtro is None or 7 in self.solo_filtro:
            self.si_igual(S['FILT'], 7,
                          lambda: self.si(S['MASK'], filtro_ccitt))

    def _asciihex_byte(self):
        b = self.b
        v = S['T10']
        # validar hex en T11/T12
        b.clear(S['T12']); b.clear(S['T11'])
        for ch in _HEX:
            val = int(ch, 16)
            self.igual_const(v, ord(ch), S['CMPF'])
            def pon(val=val):
                b.clear(S['T11'])
                b.add(S['T11'], val)
                b.clear(S['T12'])
                b.add(S['T12'], 1)
            self.si(S['CMPF'], pon)
        def hex_ok():
            self.igual_const(S['HIG'], 0, S['CMPF'])
            def primero():
                self.copia(S['NIB'], S['T11'])
                b.set(S['HIG'], 1)
            def segundo():
                self.copia(S['T0'], S['NIB'])
                for _ in range(4):
                    self.doble(S['T0'])
                b.copy(S['T11'], S['T0'], S['TMPCP'])
                b.clear(S['HIG'])
                self._sink_byte(S['T0'])
            self.si(S['CMPF'], primero)
            self.si_no(S['CMPF'], segundo)
        def nohex():
            # blancos PDF se ignoran; otro caracter invalida
            esblanco = S['T13']
            b.clear(esblanco)
            for w in (32, 10, 13, 9, 12):
                self.igual_const(v, w, S['CMPF'])
                self.si(S['CMPF'],
                        lambda: (b.clear(esblanco), b.set(esblanco, 1)))
            def malo():
                b.clear(S['ERR']); b.set(S['ERR'], 1)
            self.si_no(esblanco, malo)
        self.si(S['T12'], hex_ok)
        self.si_no(S['T12'], nohex)

    def _asciihex_impar(self):
        b = self.b
        self.copia(S['T0'], S['NIB'])
        for _ in range(4):
            self.doble(S['T0'])
        b.clear(S['HIG'])
        self._sink_byte(S['T0'])

    def _runlength_literales(self):
        b = self.b
        self.copia(S['RUNL'], S['T10'])
        b.add(S['RUNL'], 1)
        b.clear(S['INNER'])
        b.set(S['INNER'], 1)
        def vuelta():
            b.clear(S['INNER'])
            self.cond_activo(S['CMPF'])
            def activo():
                self._leer_byte_fuente(S['T10'])
                def con_byte():
                    self._sink_byte(S['T10'])
                    b.sub(S['RUNL'], 1)
                    self.igual_const(S['RUNL'], 0, S['CMPF'])
                    def termina():
                        b.clear(S['INNER'])
                    def sigue():
                        self.cond_activo(S['CMPF'])
                        self.si(S['CMPF'], lambda: b.set(S['INNER'], 1))
                    self.si(S['CMPF'], termina)
                    self.si_no(S['CMPF'], sigue)
                self.si_no(S['SRC_EOF'], con_byte)
            self.si(S['CMPF'], activo)
        b.while_(S['INNER'], vuelta)

    def _runlength_repite(self):
        b = self.b
        self.set_const(S['RUNL'], 257)
        self.resta(S['RUNL'], S['T10'])
        self._leer_byte_fuente(S['RUNB'])
        self.b.clear(S['INNER'])
        def con_byte():
            self.b.set(S['INNER'], 1)
            def vuelta():
                self.b.clear(S['INNER'])
                self.cond_activo(S['CMPF'])
                def activo():
                    self._sink_byte(S['RUNB'])
                    self.b.sub(S['RUNL'], 1)
                    self.igual_const(S['RUNL'], 0, S['CMPF'])
                    def termina():
                        self.b.clear(S['INNER'])
                    def sigue():
                        self.cond_activo(S['CMPF'])
                        self.si(S['CMPF'], lambda: self.b.set(S['INNER'], 1))
                    self.si(S['CMPF'], termina)
                    self.si_no(S['CMPF'], sigue)
                self.si(S['CMPF'], activo)
            self.b.while_(S['INNER'], vuelta)
        self.si_no(S['SRC_EOF'], con_byte)

    def _preparar_ccitt(self):
        b = self.b
        pars = self.pars
        ic = self.ic
        self.parsear_ccitt()
        self.igual_const(ic('I_CCCOLS'), 0, S['CMPF'])
        self.si(S['CMPF'], lambda: self.copia(ic('I_CCCOLS'), S['W']))
        self.igual_const(ic('I_CCROWS'), 0, S['CMPF'])
        self.si(S['CMPF'], lambda: self.copia(ic('I_CCROWS'), S['H']))
        b.clear(S['CCVAL']); b.set(S['CCVAL'], 1)
        # Columns == W, Rows == H
        self.resta_ab(S['DIFF'], ic('I_CCCOLS'), S['W'])
        b.clear(S['EQT']); b.clear(S['CMPF'])
        b.is_zero(S['DIFF'], S['CMPF'], S['EQT'], S['SCRT'])
        self.si_no(S['CMPF'], lambda: b.clear(S['CCVAL']))
        self.resta_ab(S['DIFF'], ic('I_CCROWS'), S['H'])
        b.clear(S['EQT']); b.clear(S['CMPF'])
        b.is_zero(S['DIFF'], S['CMPF'], S['EQT'], S['SCRT'])
        self.si_no(S['CMPF'], lambda: b.clear(S['CCVAL']))
        self.set_const(S['T15'], ccitt.MAX_COLUMNAS_RUNTIME)
        self.menor(S['T15'], ic('I_CCCOLS'), S['CMPF'])
        self.si(S['CMPF'], lambda: b.clear(S['CCVAL']))
        # CCLEN: fin = min(DPOS + I_LEN, LEN); CCLEN = max(0, fin - DPOS)
        self.copia(S['T0'], ic('I_DPOS'))
        b.copy(ic('I_LEN'), S['T0'], S['TMPCP'])
        self.copia(S['T1'], pars.c['LEN'])
        self.menor(S['T1'], S['T0'], S['CMPF'])
        self.si(S['CMPF'], lambda: self.copia(S['T0'], S['T1']))
        self.menor(ic('I_DPOS'), S['T0'], S['CMPF'])
        self.si(S['CMPF'], lambda: self.resta_ab(
            S['CCLEN'], S['T0'], ic('I_DPOS')))
        self.si_no(S['CMPF'], lambda: b.clear(S['CCLEN']))
        # fuente contigua
        def clasico():
            self.copia(S['CCKVAL'], ic('I_DPOS'))
        def rango():
            pars._preparar_lectura_rango('I_DPOS')
            self.copia(S['CCKVAL'], pars.c['RS_POS'])
            self.copia(S['T15'], pars.c['RG_LEN'])
            self.resta_ab(S['T15'], pars.c['RS_POS'], S['T15'])
            self.menor(S['T15'], S['CCLEN'], S['CMPF'])
            self.si(S['CMPF'], lambda: b.clear(S['CCVAL']))
        if pars.rango is None:
            clasico()
        else:
            pars._si_addr(pars.rango, rango)
            pars._si_cero_addr(pars.rango, clasico)
        def invalido():
            b.clear(S['ERR']); b.set(S['ERR'], 1)
        self.si_no(S['CCVAL'], invalido)

    # ------------------------------------------------------------------
    # ranura final
    # ------------------------------------------------------------------
    def _registrar(self):
        b = self.b
        ic = self.ic
        def rgb():
            b.clear(ic('I_CS')); b.add(ic('I_CS'), 2)
            b.clear(ic('I_NCOMP')); b.add(ic('I_NCOMP'), 3)
            b.clear(ic('I_MASK'))
            b.clear(ic('I_HIVAL'))
            for i in range(4):
                b.clear(ic('I_INV%d' % i))
        def mask():
            b.clear(ic('I_CS')); b.add(ic('I_CS'), 5)
            b.clear(ic('I_NCOMP')); b.add(ic('I_NCOMP'), 1)
            b.clear(ic('I_MASK')); b.add(ic('I_MASK'), 1)
            self.copia(ic('I_INV0'), S['INV0'])
            for i in (1, 2, 3):
                b.clear(ic('I_INV%d' % i))
        self.si(S['MASK'], mask)
        self.si_no(S['MASK'], rgb)
        self.copia(ic('I_W'), S['DW'])
        self.copia(ic('I_H'), S['DH'])
        self.set_const(ic('I_OFFCUR'), STREAM_OFFSET_BASE)
        self.guardar_slot_imagen()
        b.clear(S['USO']); b.set(S['USO'], 1)

    def emitir(self, PX0, PX1, PY0, PY1):
        b = self.b
        self.preparar_estado(PX0, PX1, PY0, PY1)
        def cuerpo():
            self.si_no(S['MASK'], lambda: self.copia(
                S['SAMP_REM'], S['SAMP_INIT']))
            self._decodificar()
            self.igual_const(S['DONE'], 1, S['CMPF'])
            ok = S['T12']
            b.clear(ok)
            b.copy(S['CMPF'], ok, S['TMPCP'])
            self.igual_const(S['ERR'], 0, S['CMPF'])
            self.y_(ok, S['CMPF'], ok)
            self.si(ok, self._registrar)
        self.si(S['VALIDO'], cuerpo)


_HEX = '0123456789ABCDEFabcdef'
