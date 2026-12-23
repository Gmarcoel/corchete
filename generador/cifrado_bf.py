"""Emisores Brainfuck reales de criptografía PDF (RC4, MD5, AES, claves).

Convierte las primitivas de ``cifrado.py`` en programas Brainfuck puros de
ocho órdenes (celdas uint64) emitidos con ``bfasm.BF`` e ``indice.py``,
pensados para ``bf2c.py`` (accesos indexados O(1) y aritmética intrínseca).
El lector BF es el que autentica y descifra en tiempo de ejecución: aquí no
se descifra nada en Python; solo se emite código BF y se describen las
disposiciones de celdas.

Cobertura real de este módulo
-----------------------------
* RC4 (KSA + PRGA) sobre buffers contiguos, con clave y longitudes en
  celdas: ``emitir_rc4_bf`` / ``disposicion_rc4``.
* MD5 completo (relleno y varios bloques) sobre un buffer contiguo:
  ``emitir_md5_bf`` / ``disposicion_md5``.
* MD5 iterado 50 veces sobre los primeros n bytes (algoritmos 2/3 de R3/R4):
  ``emitir_md5_iter50_bf``.
* Clave por objeto (algoritmo 1): MD5(clave + num(3 LE) + gen(2 LE) +
  opcional 'sAlT') y truncado a min(len(clave)+5, 16):
  ``emitir_clave_objeto_md5_bf`` / ``disposicion_clave_objeto``.
* Derivación de clave de fichero R2..R4 (algoritmos 2 y 3), autenticación
  de usuario y propietario contra /U, y emisión de la clave de fichero:
  ``emitir_clave_pdf_r2_4_bf``, ``emitir_clave_usuario_bf``,
  ``emitir_clave_propietario_bf``, ``emitir_verificar_u_bf``,
  ``emitir_autenticar_r2_4_bf``.
* AES-128/AES-256-CBC con PKCS#7 (IV = 16 primeros bytes de src):
  ``emitir_aes128_cbc_pkcs7_bf`` / ``emitir_aes256_cbc_pkcs7_bf``, y
  AES-256-CBC sin relleno con IV cero (``/UE``, ``/OE``):
  ``emitir_aes256_cbc_sin_relleno_bf``.  Key schedule y descifrado por
  bytes en tiempo de ejecución (SBOX/INV_SBOX, MUL9/11/13/14).
* SHA-256/384/512 (R5/R6): pendientes (ver ``PENDIENTES``); R5/R6 siguen
  en la ruta Python.

Contrato de celdas y buffers
----------------------------
* ``b`` debe ser un ``bfasm.BF`` plano (sin ``arena``, ``mapa``, ``hueco``
  ni ``solo=True``); las celdas son enteros sin signo de 64 bits.
* Cada emisor recibe una zona ``work`` contigua.  Su disposición la calcula
  ``disposicion_*``: empieza en la celda ``work`` con 8 celdas de pasillo
  (``R = work``), sigue con escalares, tablas estáticas y arrays de trabajo.
  Su tamaño mínimo es ``TAM_TRABAJO`` (o el valor devuelto por
  ``disposicion_*[...]['TAM_TRABAJO']``).  ``work`` no debe solapar los
  buffers externos.
* Los buffers externos (``src``, ``dst``, ``clave``, ``id0``, etc.) son
  regiones contiguas ascendentes: el byte i vive en ``base + i``.  Pueden
  estar por encima o por debajo de ``work``; el pasillo canónico derecho de
  ``indice.py`` admite corredores negativos, y ``bf2c.py`` los baja a
  ``tape[base + indice]``.  No deben pisar las celdas ``work..work+TAM-1``.
* Las longitudes llegan en celdas (``src_len``, ``clave_len``...) o como
  enteros Python en los parámetros que son constantes de emisión (revisión,
  longitud de clave, ``id0_len``...).  Los emisores no modifican la clave
  (salvo buffers de trabajo internos) y dejan los buffers de entrada
  intactos salvo que se documente lo contrario.
* Las tablas se inicializan con código BF (``b.set``/``+`` repetidos) al
  principio de cada emisor público si ``tablas=True`` (por defecto), de modo
  que un programa compilado con ``bf2c.py`` arranca en una cinta a cero.
  Con ``tablas=False`` el llamador debe haber ejecutado antes
  ``emitir_tablas_rc4_bf``/``emitir_tablas_md5_bf`` sobre la misma ``work``;
  así se encadenan derivaciones sin duplicar el código de tablas.

Límites conocidos
-----------------
* Las operaciones de byte (XOR/AND/OR/NOT) y las rotaciones se hacen con
  tablas de nibbles y de duplicar/dividir; la suma de 32 bits usa tablas
  MOD256/CARRY de 512 entradas.  No hay instrucciones nativas: el coste es
  el de los bucles BF que genera bf2c.py (O(valor) por copia/suma de byte).
* MD5 admite longitudes de mensaje de hasta 2^61-1 bytes (el campo de
  longitud es de 64 bits); el número de bloques se recorre en un bucle y
  cada bloque rellena 64 bytes.  La comparación ``pos < L`` es lineal en
  ``pos``, así que mensajes muy grandes son lentos; en PDF las entradas de
  MD5 (contraseña, /O, /P, /ID, clave por objeto) son decenas de bytes.
* ``emitir_md5_iter50_bf`` tiene ``n`` (5..16) como entero de emisión y
  supone que la digest de entrada está en un buffer de 16 bytes.
* No se validan longitudes que excedan ``cap``: los buffers de trabajo de
  MD5 y clave se dimensionan en la emisión (``msg_cap``); una entrada mayor
  puede escribir fuera de la zona de trabajo.
* RC4 con clave vacía copia la entrada tal cual (como ``cifrado.rc4``) y
  con longitud 0 escribe ``out_len=0``.
"""

from __future__ import annotations

from bfasm import BF, SCRATCH
import indice


# ---------------------------------------------------------------------------
# 0. Utilidades de emisión, disposición y acceso a buffers.
# ---------------------------------------------------------------------------

def _comprobar_bf(b):
    if not isinstance(b, BF):
        raise TypeError('se esperaba bfasm.BF')
    if b.solo or b.hueco:
        raise ValueError('cifrado_bf requiere un BF sin solo=False ni hueco')
    # Se admite un BF con arena/mapa del lector (p. ej. Parser) SI tiene
    # región lineal (b.lineal) y todas las celdas de cifrado/buffers se
    # colocan en ella (dirección física == lógica, contigua).  Un BF con
    # arena de paso 2 sin región lineal usaría K logical != físico en
    # _leer/_escribir.
    if (b.arena is not None or b.mapa is not None) and \
            getattr(b, 'lineal', None) is None:
        raise ValueError('cifrado_bf requiere un BF plano o con región '
                         'lineal (b.lineal) para celdas contiguas')


def _poner(b, addr, val):
    """addr = val con BF corto para byte (0..255) o valor moderado."""
    val = int(val) & 0xFFFFFFFFFFFFFFFF
    if val <= 255:
        b.at(addr)
        b.emit('[-]')
        if val:
            b.emit('+' * val)
        return
    if val <= 8192:
        b.at(addr)
        b.emit('[-]')
        b.emit('+' * val)
        return
    b.set(addr, val)


def _init_tabla(b, base, valores):
    """Escribe una tabla ascendente con código BF (b.at por celda)."""
    for i, v in enumerate(valores):
        _poner(b, base + i, int(v))


def _copia(b, dst, src, tmp):
    """dst = src; conserva src; tmp debe valer 0 y queda a 0."""
    assert dst != src
    b.clear(dst)
    b.copy(src, dst, tmp)


def _suma(b, dst, src, tmp):
    """dst += src; conserva src; tmp debe valer 0 y queda a 0."""
    b.copy(src, dst, tmp)


def _resta(b, dst, src, tmp):
    """dst -= src (módulo 2^64); conserva src; tmp queda a 0."""
    b.sub_cell(dst, src, tmp)


def _cero(b, a, out, tmp):
    """out = 1 si a == 0; si no 0.  Conserva a; destruye tmp."""
    b.is_zero(a, out, tmp, SCRATCH)


def _igual(b, a, c, out, t1, tmp):
    """out = 1 si a == c; si no 0.  Conserva a y c; t1, tmp a cero."""
    _copia(b, t1, a, tmp)
    _resta(b, t1, c, tmp)
    b.is_zero(t1, out, tmp, SCRATCH)
    b.clear(t1)


def _menor(b, a, c, out, P):
    """out = 1 si a < c; si no 0 (b.lt con temporales de P)."""
    t = P.lt
    for x in t:
        b.clear(x)
    b.lt(a, c, out, t[0], t[1], t[2], scratch=t[3])
    for x in t:
        b.clear(x)


class _Plan:
    """Reparte escalares, tablas y arrays dentro de la zona ``work``."""

    def __init__(self, work):
        self.work = int(work)
        self.R = self.work
        self._p = self.work + 8          # pasillo R..R+7 reservado
        self.dir = {}
        self.arrays = {}
        self.rails = {}
        self.limpiables = []             # arrays a limpiar al empezar
        self.tablas = []                 # nombres de tablas estáticas

    def c(self, nombre, n=1):
        if nombre not in self.dir:
            base = self._p
            self.dir[nombre] = base
            self._p += n
        return self.dir[nombre]

    def arr(self, nombre, n, limpiar=True, rail=False):
        if nombre not in self.arrays:
            if rail:
                # 8 celdas de pasillo propias junto al array: el salto
                # canónico de indice.py queda corto (K=7) y el .bf no se
                # hincha con saltos literales enormes en cada acceso.
                self.rails[nombre] = self._p
                self._p += 8
            base = self._p
            self.arrays[nombre] = (base, n)
            self._p += n
            if limpiar:
                self.limpiables.append((base, n))
        return self.arrays[nombre][0]

    def rail(self, nombre):
        if nombre in self.rails:
            return self.rails[nombre]
        return self.R

    def tabla(self, nombre, valores):
        base = self.arr(nombre, len(valores), limpiar=False, rail=True)
        self.tablas.append((nombre, base, valores))
        return base

    def base(self, nombre):
        if nombre in self.dir:
            return self.dir[nombre]
        return self.arrays[nombre][0]

    def __getitem__(self, nombre):
        return self.base(nombre)

    @property
    def tam(self):
        return self._p - self.work

    def limpiar(self, b):
        for base, n in self.limpiables:
            for i in range(n):
                b.clear(base + i)


def _leer(b, basebuf, idx, out, R, tmp):
    """out = buf[idx] en buffer contiguo ascendente (pasillo de indice.py).

    Invariantes: R y tmp valen 0 al entrar; al salir R y tmp valen 0.
    El pasillo R se elige pegado al array (rail) para que el salto K del
    BF sea corto; el valor se mueve de R a ``out`` con un bucle destructivo.
    """
    K = basebuf - R - 1
    b.copy(idx, R, tmp)
    b.add(R, 1)
    b.at(R)
    b.emit(indice._lectura_der(K))
    b.clear(out)
    b.move(R, out)


def _escribir(b, basebuf, idx, val, R, tmp):
    """buf[idx] = val en buffer contiguo ascendente."""
    K = basebuf - R - 1
    b.copy(idx, R, tmp)
    b.add(R, 1)
    b.copy(val, R + 2, tmp)
    b.at(R)
    b.emit(indice._escritura_der(K))


def _init_tablas(b, P):
    for nombre, base, valores in P.tablas:
        _init_tabla(b, base, valores)


def _data_byte():
    return {
        'HI': [i >> 4 for i in range(256)],
        'LO': [i & 15 for i in range(256)],
        'NIB16': [i * 16 for i in range(16)],
        'AND16': [(i & 15) & (i >> 4) for i in range(256)],
        'OR16': [(i & 15) | (i >> 4) for i in range(256)],
        'XOR16': [(i & 15) ^ (i >> 4) for i in range(256)],
        'NOT16': [(~i) & 15 for i in range(16)],
        'MOD256': [i & 255 for i in range(512)],
        'CARRY': [i >> 8 for i in range(512)],
        'MUL2': [(i << 1) & 255 for i in range(256)],
        'DIV2': [i >> 1 for i in range(256)],
    }


_BYTE_TABLAS = {
    'HI': 256, 'LO': 256, 'NIB16': 16, 'AND16': 256, 'OR16': 256,
    'XOR16': 256, 'NOT16': 16, 'MOD256': 512, 'CARRY': 512,
    'MUL2': 256, 'DIV2': 256,
}


def _plan_byte(work, nombres):
    P = _Plan(work)
    datos = _data_byte()
    for n in nombres:
        P.tabla(n, datos[n])
    return P


def _op_byte(b, P, tabla, a, c, out, t):
    """out = a OP c (bytes) con tabla de 256 entradas sobre nibbles.

    Conserva a y c; ``t`` es una lista de 12 celdas temporales (a cero al
    entrar y al salir).  ``tabla`` es 'AND16', 'OR16' o 'XOR16'.
    """
    tmp = P["ctmp"]
    Rhi = P.rail('HI')
    Rlo = P.rail('LO')
    Rnib = P.rail('NIB16')
    Rtab = P.rail(tabla)
    _leer(b, P['HI'], a, t[0], Rhi, tmp)
    _leer(b, P['LO'], a, t[1], Rlo, tmp)
    _leer(b, P['HI'], c, t[2], Rhi, tmp)
    _leer(b, P['LO'], c, t[3], Rlo, tmp)
    _leer(b, P['NIB16'], t[0], t[4], Rnib, tmp)
    _suma(b, t[4], t[2], tmp)
    _leer(b, P[tabla], t[4], t[5], Rtab, tmp)
    _leer(b, P['NIB16'], t[1], t[6], Rnib, tmp)
    _suma(b, t[6], t[3], tmp)
    _leer(b, P[tabla], t[6], t[7], Rtab, tmp)
    _leer(b, P['NIB16'], t[5], t[8], Rnib, tmp)
    _suma(b, t[8], t[7], tmp)
    _copia(b, out, t[8], tmp)
    for x in t:
        b.clear(x)


def _not_byte(b, P, a, out, t):
    """out = (~a) & 255; conserva a; t lista de 4 temporales a cero."""
    tmp = P["ctmp"]
    _leer(b, P['HI'], a, t[0], P.rail('HI'), tmp)
    _leer(b, P['LO'], a, t[1], P.rail('LO'), tmp)
    _leer(b, P['NOT16'], t[0], t[2], P.rail('NOT16'), tmp)
    _leer(b, P['NOT16'], t[1], t[3], P.rail('NOT16'), tmp)
    # t[2] = hi~(a) en 0..15; pasar a byte via NIB16 en t[4]
    _leer(b, P['NIB16'], t[2], t[4], P.rail('NIB16'), tmp)
    _suma(b, t[4], t[3], tmp)
    _copia(b, out, t[4], tmp)
    for x in t:
        b.clear(x)


# ---------------------------------------------------------------------------
# 1. RC4 (KSA + PRGA).
# ---------------------------------------------------------------------------

def _plan_rc4(work):
    P = _plan_byte(work, ['MOD256', 'HI', 'LO', 'NIB16', 'XOR16'])
    P.arr('S', 256, rail=True)
    for nombre in ('i', 'j', 'ki', 't', 'sw', 'sum', 'rest', 'pos',
                   'idx', 'kbyte', 'val', 'flag', 'eq', 'nz', 'tmp2', 'ctmp'):
        P.c(nombre)
    _bop = P.arr('op', 12, limpiar=True)
    P.op_cells = [_bop + i for i in range(12)]
    P.lt = [P.c('lt%d' % i) for i in range(4)]
    return P


def disposicion_rc4(work=0):
    """Celdas y tamaño de la zona de trabajo del emisor RC4."""
    P = _plan_rc4(work)
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'S': P['S'], 'tablas': {'MOD256': P['MOD256'],
                                    'HI': P['HI'], 'LO': P['LO'],
                                    'NIB16': P['NIB16'],
                                    'XOR16': P['XOR16']}}


TAMANO_TRABAJO_RC4 = _plan_rc4(0).tam


def emitir_tablas_rc4_bf(b, *, work):
    """Inicializa las tablas estáticas de RC4 en ``work`` (sin escalares)."""
    _comprobar_bf(b)
    P = _plan_rc4(work)
    _init_tablas(b, P)
    return disposicion_rc4(work)


def emitir_rc4_bf(b, *, clave, clave_len, src, dst, src_len, out_len,
                  work, tabla=True, **kw):
    """Emite RC4 (cifra y descifra igual) sobre un buffer contiguo.

    Entrada: ``src[0..src_len-1]``; clave ``clave[0..clave_len-1]``.
    Salida: ``dst[0..out_len-1]`` y ``out_len = src_len``.  Si
    ``clave_len == 0`` copia ``src`` a ``dst`` sin cifrar (como
    ``cifrado.rc4``); si ``src_len == 0`` no toca ``dst`` y ``out_len = 0``.
    Conserva ``src``, ``clave``, ``src_len`` y ``clave_len``.
    Devuelve el diccionario de disposición.
    """
    _comprobar_bf(b)
    P = _plan_rc4(work)
    if tabla:
        _init_tablas(b, P)
    for nombre in P.dir:
        b.clear(P[nombre])
    for i in range(256):
        b.clear(P['S'] + i)
    for x in P.lt:
        b.clear(x)
    R = P.R
    RS = P.rail('S')
    RM = P.rail('MOD256')
    tmp = P["ctmp"]
    t = P.op_cells

    # S[i] = i
    b.clear(P['i'])
    b.clear(P['rest'])
    b.set(P['rest'], 256)

    def init_s():
        _copia(b, P['val'], P['i'], tmp)
        _escribir(b, P['S'], P['i'], P['val'], RS, tmp)
        b.add(P['i'], 1)
        b.sub(P['rest'], 1)
    b.while_(P['rest'], init_s)

    # ¿clave vacía? -> copia directa
    b.is_zero(clave_len, P['flag'], tmp, SCRATCH)

    def clave_vacia():
        b.clear(P['pos'])
        b.copy(src_len, P['rest'], tmp)

        def copia_loop():
            _leer(b, src, P['pos'], P['val'], R, tmp)
            _escribir(b, dst, P['pos'], P['val'], R, tmp)
            b.add(P['pos'], 1)
            b.sub(P['rest'], 1)
        b.while_(P['rest'], copia_loop)
        _copia(b, out_len, src_len, tmp)
    b.if_(P['flag'], clave_vacia)

    # Clave no vacía: KSA + PRGA (bajo if sobre nz para no ejecutar con
    # clave_len == 0).
    b.is_zero(clave_len, P['flag'], tmp, SCRATCH)
    b.not_(P['flag'], P['nz'], tmp)

    def no_vacia():
        # KSA
        b.clear(P['i']); b.clear(P['j']); b.clear(P['ki'])
        b.set(P['rest'], 256)

        def ksa():
            _leer(b, P['S'], P['i'], P['sw'], RS, tmp)
            _copia(b, P['sum'], P['j'], tmp)
            _suma(b, P['sum'], P['sw'], tmp)
            _leer(b, P['MOD256'], P['sum'], P['t'], RM, tmp)
            _leer(b, clave, P['ki'], P['kbyte'], R, tmp)
            _suma(b, P['t'], P['kbyte'], tmp)
            _leer(b, P['MOD256'], P['t'], P['sum'], RM, tmp)
            _copia(b, P['j'], P['sum'], tmp)
            _leer(b, P['S'], P['j'], P['val'], RS, tmp)
            _escribir(b, P['S'], P['i'], P['val'], RS, tmp)
            _escribir(b, P['S'], P['j'], P['sw'], RS, tmp)
            # i = (i + 1) & 255; ki = (ki + 1) mod clave_len
            b.add(P['i'], 1)
            _leer(b, P['MOD256'], P['i'], P['t'], RM, tmp)
            _copia(b, P['i'], P['t'], tmp)
            b.add(P['ki'], 1)
            _igual(b, P['ki'], clave_len, P['eq'], P['t'], tmp)
            _copia(b, P['flag'], P['eq'], tmp)

            def resetea_ki():
                b.clear(P['ki'])
            b.if_(P['flag'], resetea_ki)
            b.sub(P['rest'], 1)
        b.while_(P['rest'], ksa)
        # PRGA
        b.clear(P['i']); b.clear(P['j']); b.clear(P['pos'])
        b.copy(src_len, P['rest'], tmp)

        def prga():
            b.add(P['i'], 1)
            _leer(b, P['MOD256'], P['i'], P['t'], RM, tmp)
            _copia(b, P['i'], P['t'], tmp)
            _leer(b, P['S'], P['i'], P['sw'], RS, tmp)
            _copia(b, P['sum'], P['j'], tmp)
            _suma(b, P['sum'], P['sw'], tmp)
            _leer(b, P['MOD256'], P['sum'], P['t'], RM, tmp)
            _copia(b, P['j'], P['t'], tmp)
            _leer(b, P['S'], P['j'], P['val'], RS, tmp)
            _escribir(b, P['S'], P['i'], P['val'], RS, tmp)
            _escribir(b, P['S'], P['j'], P['sw'], RS, tmp)
            _copia(b, P['sum'], P['sw'], tmp)
            _suma(b, P['sum'], P['val'], tmp)
            _leer(b, P['MOD256'], P['sum'], P['idx'], RM, tmp)
            _leer(b, P['S'], P['idx'], P['kbyte'], RS, tmp)
            _leer(b, src, P['pos'], P['t'], R, tmp)
            _op_byte(b, P, 'XOR16', P['t'], P['kbyte'], P['val'], t)
            _escribir(b, dst, P['pos'], P['val'], R, tmp)
            b.add(P['pos'], 1)
            b.sub(P['rest'], 1)
        b.while_(P['rest'], prga)
        _copia(b, out_len, src_len, tmp)

    # b.if_ consume nz: el cuerpo no debe escribir nz
    b.if_(P['nz'], no_vacia)
    return disposicion_rc4(work)


# ---------------------------------------------------------------------------
# 2. MD5 (bytes de 8 bits + aritmética de 32 bits por bytes; bucle runtime).
# ---------------------------------------------------------------------------

_MD5_K = [int(abs(__import__('math').sin(i + 1)) * (1 << 32)) & 0xFFFFFFFF
          for i in range(64)]
_MD5_S = ([7, 12, 17, 22] * 4 + [5, 9, 14, 20] * 4 +
          [4, 11, 16, 23] * 4 + [6, 10, 15, 21] * 4)


def _md5_le_bytes(v):
    v &= 0xFFFFFFFF
    return [(v >> (8 * i)) & 255 for i in range(4)]


def _plan_md5(work):
    P = _Plan(work)
    datos = _data_byte()
    # Tablas "calientes" abajo: cerca de los escalares.
    for n in ('HI', 'LO', 'NIB16', 'XOR16', 'AND16', 'OR16', 'NOT16'):
        P.tabla(n, datos[n])
    # Arrays y escalares internos (zona caliente en medio).
    P.arr('blk', 64, limpiar=False, rail=True)
    for nombre in ('W0', 'W1', 'W2', 'W3', 'W4', 'TW', 'XW', 'FW', 'NW'):
        P.arr(nombre, 4, limpiar=False, rail=(nombre == 'TW'))
    P.arr('CT', 16, limpiar=False)
    P.arr('lb', 8, limpiar=False)
    _bop = P.arr('op', 12, limpiar=False)
    P.op_cells = [_bop + i for i in range(12)]
    P.lt = [P.c('lt%d' % i) for i in range(4)]
    _bar = P.arr('ar', 16, limpiar=False)
    P.arit_cells = [_bar + i for i in range(16)]
    nombres = [
        'pos', 'rest', 'rem', 'bi', 'jrest', 'pad_done', 'es_ultimo',
        'L', 'bitlen', 'f1', 'f2', 'f3', 'f4', 'cond', 'cond2', 'inv',
        'tag', 't0', 't1', 't2', 't3', 't4', 't5', 'z0', 'z1', 'z2', 'z3',
        'ctmp', 'carry', 'dqA', 'dqB', 'c16', 'c32', 'c48', 'c65', 'val',
        'round', 'rrest', 'cF', 'cG', 'cH', 'cI', 'ttmp', 'gi', 'gidx',
        'kidx', 'sq', 'sr', 'ihi', 'ilo', 'rb', 'xhi', 'xlo', 'zsh',
        'nf', 'cumn']
    for n in nombres:
        P.c(n)
    P.md5_scalars = nombres
    # Tablas de constantes del bucle de 64 rondas (junto a la zona caliente).
    G4 = []
    K = []
    for i in range(64):
        if i < 16:
            g = i
        elif i < 32:
            g = (5 * i + 1) % 16
        elif i < 48:
            g = (3 * i + 5) % 16
        else:
            g = (7 * i) % 16
        G4.append(g * 4)
        K.extend(_md5_le_bytes(_MD5_K[i]))
    P.tabla('G4', G4)
    P.tabla('K', K)
    P.tabla('K4', [4 * i for i in range(64)])
    P.tabla('SQ', [s >> 3 for s in _MD5_S])
    P.tabla('SR', [s & 7 for s in _MD5_S])
    P.tabla('MOD4', [i & 3 for i in range(8)])
    # Tablas grandes de aritmética de bytes arriba.
    for n in ('MOD256', 'CARRY', 'MUL2', 'DIV2'):
        P.tabla(n, datos[n])
    return P


def _md5_limpiar(b, P):
    """Deja a cero el estado y los temporales internos de MD5 (no tablas)."""
    for i in range(64):
        b.clear(P['blk'] + i)
    for nombre in ('W0', 'W1', 'W2', 'W3', 'W4', 'TW', 'XW', 'FW', 'NW'):
        for i in range(4):
            b.clear(P[nombre] + i)
    for i in range(16):
        b.clear(P['CT'] + i)
    for i in range(8):
        b.clear(P['lb'] + i)
    for n in P.md5_scalars:
        b.clear(P[n])
    for x in P.lt:
        b.clear(x)
    for x in P.op_cells:
        b.clear(x)
    for x in P.arit_cells:
        b.clear(x)


def disposicion_md5(work=0):
    """Celdas y tamaño de la zona de trabajo del emisor MD5."""
    P = _plan_md5(work)
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'blk': P['blk'], 'W0': P['W0'], 'W1': P['W1'],
            'W2': P['W2'], 'W3': P['W3'], 'W4': P['W4'],
            'tablas': {n: P[n] for n in P.tablas_nombres()}}


def _tablas_nombres(self):
    return [n for n, _b, _v in self.tablas]


_Plan.tablas_nombres = _tablas_nombres

TAMANO_TRABAJO_MD5 = _plan_md5(0).tam


def emitir_tablas_md5_bf(b, *, work):
    """Inicializa las tablas estáticas de MD5 en ``work``."""
    _comprobar_bf(b)
    P = _plan_md5(work)
    _init_tablas(b, P)
    return disposicion_md5(work)


def _md5_add32(b, P, dst, a, c):
    """dst = (a + c) mod 2^32; palabras de 4 bytes LE en celdas contiguas."""
    tmp = P['ctmp']
    t0 = P['t0']
    carry = P['carry']
    RM = P.rail('MOD256')
    RC = P.rail('CARRY')
    b.clear(carry)
    for j in range(4):
        _copia(b, t0, a + j, tmp)
        _suma(b, t0, c + j, tmp)
        _suma(b, t0, carry, tmp)
        _leer(b, P['MOD256'], t0, dst + j, RM, tmp)
        _leer(b, P['CARRY'], t0, carry, RC, tmp)


def _md5_rol32(b, P, src, s, dst):
    """dst = ROL32(src, s) por bytes; s constante 0..31; admite dst==src."""
    tmp = P['ctmp']
    RM2 = P.rail('MUL2')
    RD2 = P.rail('DIV2')
    z0, z1, z2 = P['z0'], P['z1'], P['z2']
    q, r = divmod(s, 8)
    if r == 0:
        for j in range(4):
            _copia(b, dst + j, src + ((j - q) % 4), tmp)
        return
    for j in range(4):
        _copia(b, z0, src + ((j - q) % 4), tmp)
        for _ in range(r):
            _leer(b, P['MUL2'], z0, z1, RM2, tmp)
            _copia(b, z0, z1, tmp)
        _copia(b, z1, src + ((j - q - 1) % 4), tmp)
        for _ in range(8 - r):
            _leer(b, P['DIV2'], z1, z2, RD2, tmp)
            _copia(b, z1, z2, tmp)
        _suma(b, z0, z1, tmp)
        _copia(b, dst + j, z0, tmp)


def _md5_compresion(b, P):
    """Un bloque de 64 bytes en ``blk`` actualiza W0..W3 (bucle de 64 rondas)."""
    W0, W1, W2, W3 = P['W0'], P['W1'], P['W2'], P['W3']
    TW, XW, FW, NW = P['TW'], P['XW'], P['FW'], P['NW']
    blk = P['blk']
    Rblk = P.rail('blk')
    RTW = P.rail('TW')
    RG4 = P.rail('G4')
    RK = P.rail('K')
    RK4 = P.rail('K4')
    RSQ = P.rail('SQ')
    RSR = P.rail('SR')
    RM4 = P.rail('MOD4')
    RM2 = P.rail('MUL2')
    RD2 = P.rail('DIV2')
    tmp = P['ctmp']
    op = P.op_cells
    z0, z1 = P['z0'], P['z1']
    # Guarda el estado inicial (A,B,C,D) para la suma final del bloque.
    CT = P['CT']
    for j in range(16):
        _copia(b, CT + j, P['W0'] + j, tmp)
    b.clear(P['round'])
    b.set(P['rrest'], 64)

    def cuerpo():
        r = P['round']
        # tipo de ronda: cF=(r<16), cG=(r<32 && !cF), cH=(r<48 && !cF2),
        # cI=(r>=48)
        _poner(b, P['c16'], 16)
        _poner(b, P['c32'], 32)
        _poner(b, P['c48'], 48)
        b.clear(P['f1'])
        _menor(b, r, P['c16'], P['f1'], P)
        b.clear(P['f2'])
        _menor(b, r, P['c32'], P['f2'], P)
        b.clear(P['f3'])
        _menor(b, r, P['c48'], P['f3'], P)
        _copia(b, P['cF'], P['f1'], tmp)
        _copia(b, P['cG'], P['f2'], tmp)
        _copia(b, P['ttmp'], P['f1'], tmp)
        b.if_(P['ttmp'], lambda: b.clear(P['cG']))
        _copia(b, P['cH'], P['f3'], tmp)
        _copia(b, P['ttmp'], P['f2'], tmp)
        b.if_(P['ttmp'], lambda: b.clear(P['cH']))
        b.not_(P['f3'], P['cI'], tmp, SCRATCH)

        # F/G/H/I -> FW
        def rama_F():
            for j in range(4):
                _op_byte(b, P, 'XOR16', W2 + j, W3 + j, z0, op)
                _op_byte(b, P, 'AND16', W1 + j, z0, z1, op)
                _op_byte(b, P, 'XOR16', W3 + j, z1, FW + j, op)

        def rama_G():
            for j in range(4):
                _op_byte(b, P, 'XOR16', W1 + j, W2 + j, z0, op)
                _op_byte(b, P, 'AND16', W3 + j, z0, z1, op)
                _op_byte(b, P, 'XOR16', W2 + j, z1, FW + j, op)

        def rama_H():
            for j in range(4):
                _op_byte(b, P, 'XOR16', W1 + j, W2 + j, z0, op)
                _op_byte(b, P, 'XOR16', z0, W3 + j, FW + j, op)

        def rama_I():
            for j in range(4):
                _not_byte(b, P, W3 + j, z0, op)
                _op_byte(b, P, 'OR16', W1 + j, z0, z1, op)
                _op_byte(b, P, 'XOR16', W2 + j, z1, FW + j, op)

        for cond, body in ((P['cF'], rama_F), (P['cG'], rama_G),
                           (P['cH'], rama_H), (P['cI'], rama_I)):
            _copia(b, P['ttmp'], cond, tmp)
            b.if_(P['ttmp'], body)

        # XW = blk[G4[r] .. +3]
        _leer(b, P['G4'], r, P['gi'], RG4, tmp)
        _copia(b, P['gidx'], P['gi'], tmp)
        for j in range(4):
            _leer(b, blk, P['gidx'], XW + j, Rblk, tmp)
            b.add(P['gidx'], 1)
        # TW = W0 + FW + XW
        _md5_add32(b, P, TW, W0, FW)
        _md5_add32(b, P, TW, TW, XW)
        # XW = K[K4[r] .. +3]; TW += XW
        _leer(b, P['K4'], r, P['kidx'], RK4, tmp)
        for j in range(4):
            _leer(b, P['K'], P['kidx'], XW + j, RK, tmp)
            b.add(P['kidx'], 1)
        _md5_add32(b, P, TW, TW, XW)
        # s: sq = SQ[r] (q de bytes), rb = SR[r] (bits)
        _leer(b, P['SQ'], r, P['sq'], RSQ, tmp)
        _leer(b, P['SR'], r, P['rb'], RSR, tmp)
        # FW = ROL32(TW, sq*8 + rb), con bucles runtime de MUL2/DIV2
        for j in range(4):
            _poner(b, z0, 4 + j)
            _resta(b, z0, P['sq'], tmp)
            _leer(b, P['MOD4'], z0, P['ihi'], RM4, tmp)
            _poner(b, z0, 3 + j)
            _resta(b, z0, P['sq'], tmp)
            _leer(b, P['MOD4'], z0, P['ilo'], RM4, tmp)
            _leer(b, TW, P['ihi'], P['xhi'], RTW, tmp)
            _leer(b, TW, P['ilo'], P['xlo'], RTW, tmp)
            _copia(b, P['zsh'], P['rb'], tmp)

            def izq():
                _leer(b, P['MUL2'], P['xhi'], z0, RM2, tmp)
                _copia(b, P['xhi'], z0, tmp)
                b.sub(P['zsh'], 1)
            b.while_(P['zsh'], izq)
            _poner(b, P['zsh'], 8)
            _resta(b, P['zsh'], P['rb'], tmp)

            def der():
                _leer(b, P['DIV2'], P['xlo'], z0, RD2, tmp)
                _copia(b, P['xlo'], z0, tmp)
                b.sub(P['zsh'], 1)
            b.while_(P['zsh'], der)
            _suma(b, P['xhi'], P['xlo'], tmp)
            _copia(b, FW + j, P['xhi'], tmp)
        # NW = W1 + FW; rotar W0<-W3<-W2<-W1<-NW
        _md5_add32(b, P, NW, W1, FW)
        for j in range(4):
            _copia(b, W0 + j, W3 + j, tmp)
            _copia(b, W3 + j, W2 + j, tmp)
            _copia(b, W2 + j, W1 + j, tmp)
            _copia(b, W1 + j, NW + j, tmp)
        b.add(P['round'], 1)
        b.sub(P['rrest'], 1)

    b.while_(P['rrest'], cuerpo)
    # A += a0, B += b0, C += c0, D += d0 (módulo 2^32).
    for k in range(4):
        _md5_add32(b, P, P['W0'] + k * 4, P['W0'] + k * 4, CT + k * 4)


def _md5_hash(b, P, src, src_len_celda, dst):
    """Emite MD5(src[0..len-1]) -> dst[0..15] (dst puede ser src)."""
    R = P.R
    tmp = P['ctmp']
    _md5_limpiar(b, P)
    for base, v in ((P['W0'], 0x67452301), (P['W1'], 0xEFCDAB89),
                    (P['W2'], 0x98BADCFE), (P['W3'], 0x10325476)):
        for j, bv in enumerate(_md5_le_bytes(v)):
            _poner(b, base + j, bv)
    _copia(b, P['L'], src_len_celda, tmp)
    _poner(b, P['c65'], 65)
    ar = P.arit_cells
    for x in ar:
        b.clear(x)
    indice.desplazar_izq_pow2(b, anchor=ar[0], shift=3, val=P['L'],
                              out=P['bitlen'], kcell=ar[1], t1=ar[2])
    cur = P['bitlen']
    for i in range(8):
        for x in ar:
            b.clear(x)
        q = P['dqB'] if cur == P['dqA'] else P['dqA']
        indice.descomponer_pow2(b, anchor=ar[0], shift=8, val=cur,
                                q=q, rem=P['lb'] + i, kcell=ar[1],
                                flag=ar[2], less=ar[3], ge=ar[4],
                                t1=ar[5], t2=ar[6], t3=ar[7], t4=ar[8])
        cur = q
    _copia(b, P['rem'], P['L'], tmp)
    b.add(P['rem'], 9)

    def cuerpo_bloque():
        b.clear(P['es_ultimo'])
        _menor(b, P['rem'], P['c65'], P['es_ultimo'], P)
        b.clear(P['bi'])
        b.set(P['jrest'], 64)

        def fill_loop():
            b.clear(P['cond'])
            _menor(b, P['pos'], P['L'], P['cond'], P)
            _copia(b, P['cond2'], P['cond'], tmp)

            def rama_copia():
                _leer(b, src, P['pos'], P['val'], R, tmp)
                _escribir(b, P['blk'], P['bi'], P['val'], P.rail('blk'), tmp)
                b.add(P['pos'], 1)
            b.if_(P['cond2'], rama_copia)
            b.not_(P['cond'], P['inv'], tmp, SCRATCH)
            _copia(b, P['cond2'], P['inv'], tmp)

            def rama_pad():
                b.not_(P['pad_done'], P['inv'], tmp, SCRATCH)
                _copia(b, P['cond2'], P['inv'], tmp)
                b.clear(P['val'])

                def pone_80():
                    b.add(P['val'], 0x80)
                    b.set(P['pad_done'], 1)
                b.if_(P['cond2'], pone_80)
                _escribir(b, P['blk'], P['bi'], P['val'], P.rail('blk'), tmp)
            b.if_(P['cond2'], rama_pad)
            b.add(P['bi'], 1)
            b.sub(P['jrest'], 1)
        b.while_(P['jrest'], fill_loop)
        _copia(b, P['tag'], P['es_ultimo'], tmp)

        def pon_longitud():
            for k in range(8):
                _copia(b, P['blk'] + 56 + k, P['lb'] + k, tmp)
        b.if_(P['tag'], pon_longitud)
        _md5_compresion(b, P)
        _copia(b, P['tag'], P['es_ultimo'], tmp)
        b.if_(P['tag'], lambda: b.clear(P['rem']))
        b.not_(P['es_ultimo'], P['inv'], tmp, SCRATCH)
        _copia(b, P['tag'], P['inv'], tmp)
        b.if_(P['tag'], lambda: b.sub(P['rem'], 64))

    b.while_(P['rem'], cuerpo_bloque)
    for j in range(16):
        _copia(b, dst + j, P['W0'] + j, tmp)


def emitir_md5_bf(b, *, src, src_len, dst, work, out_len=None, tabla=True,
                  **kw):
    """Emite MD5(src[0..src_len-1]) -> dst[0..15] (bytes LE de la digest).

    ``dst`` es un buffer de 16 celdas fuera de la zona ``work``.  Puede
    coincidir con ``src`` (la digest se escribe al terminar): seguro si el
    mensaje ya no se necesita después.  Conserva ``src_len``.  Si ``out_len``
    no es None escribe 16 en esa celda.
    """
    _comprobar_bf(b)
    P = _plan_md5(work)
    if tabla:
        _init_tablas(b, P)
    _md5_hash(b, P, src, src_len, dst)
    if out_len is not None:
        _poner(b, out_len, 16)
    return disposicion_md5(work)


def disposicion_md5_iter50(work=0):
    P = _plan_md5(work)
    P.arr('aux16', 16, limpiar=False)
    P.c('mlen')
    P.c('iter50')
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'aux16': P['aux16'], 'mlen': P['mlen'], 'iter50': P['iter50']}


TAMANO_TRABAJO_MD5_ITER50 = disposicion_md5_iter50(0)['TAM_TRABAJO']


def emitir_md5_iter50_bf(b, *, src, dst, n, work, out_len=None, tabla=True,
                         **kw):
    """MD5 iterado 50 veces (algoritmos 2/3 de R3/R4).

    ``src`` es la digest inicial de 16 bytes (se usan sus ``n`` primeros
    bytes); cada iteración hace ``d = MD5(d[:n])``; se repite 50 veces y se
    escribe la digest final de 16 bytes en ``dst`` (puede ser ``src``).
    ``n`` es un entero 5..16 (longitud de clave en bytes).
    """
    _comprobar_bf(b)
    n = int(n)
    assert 5 <= n <= 16, n
    P = _plan_md5(work)
    aux = P.arr('aux16', 16, limpiar=False)
    mlen = P.c('mlen')
    iter50 = P.c('iter50')
    if tabla:
        _init_tablas(b, P)
    tmp = P['ctmp']
    for i in range(n):
        _copia(b, aux + i, src + i, tmp)
    _poner(b, mlen, n)
    b.clear(iter50)
    b.set(iter50, 50)

    def paso():
        _md5_hash(b, P, aux, mlen, aux)
        b.sub(iter50, 1)
    b.while_(iter50, paso)
    for i in range(16):
        _copia(b, dst + i, aux + i, tmp)
    if out_len is not None:
        _poner(b, out_len, 16)
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'aux16': aux, 'mlen': mlen, 'iter50': iter50}


# ---------------------------------------------------------------------------
# 3. Claves PDF R2..R4: algoritmo 1 (por objeto), relleno de contraseña y
#    algoritmos 2/3 (clave de fichero).
# ---------------------------------------------------------------------------

_PAD = (b'\x28\xbf\x4e\x5e\x4e\x75\x8a\x41\x64\x00\x4e\x56\xff\xfa'
        b'\x01\x08\x2e\x2e\x00\xb6\xd0\x68\x3e\x80\x2f\x0c\xa9\xfe'
        b'\x64\x53\x69\x7a')


def _plan_pad(work):
    P = _Plan(work)
    P.tabla('PAD', list(_PAD))
    for n in ('pos', 'rest', 'cond', 'cond2', 'inv', 'val', 'ctmp', 'pidx'):
        P.c(n)
    P.lt = [P.c('lt%d' % i) for i in range(4)]
    return P


def disposicion_pad(work=0):
    P = _plan_pad(work)
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'PAD': {n: P[n] for n, _b, _v in P.tablas}}


TAMANO_TRABAJO_PAD = _plan_pad(0).tam


def emitir_pad_contrasena_r2_4_bf(b, *, contrasena, contrasena_len, dst,
                                  work, tabla=True):
    """Rellena la contraseña R2..R4 (algoritmo 2) en ``dst[0..31]``.

    Copia ``contrasena[0..min(contrasena_len,32)-1]`` y completa hasta 32
    bytes con el PAD estándar.  Conserva la entrada; ``dst`` es un buffer
    contiguo de 32 celdas distinto de ``work``.
    """
    _comprobar_bf(b)
    P = _plan_pad(work)
    if tabla:
        _init_tablas(b, P)
    tmp = P['ctmp']
    for n in ('pos', 'rest', 'cond', 'cond2', 'inv', 'val', 'ctmp', 'pidx'):
        b.clear(P[n])
    for x in P.lt:
        b.clear(x)
    R = P.R
    RPAD = P.rail('PAD')
    b.clear(P['pos'])
    b.set(P['rest'], 32)

    def paso():
        b.clear(P['cond'])
        _menor(b, P['pos'], contrasena_len, P['cond'], P)
        _copia(b, P['cond2'], P['cond'], tmp)

        def es_dato():
            _leer(b, contrasena, P['pos'], P['val'], R, tmp)
            _escribir(b, dst, P['pos'], P['val'], R, tmp)
        b.if_(P['cond2'], es_dato)
        b.not_(P['cond'], P['inv'], tmp, SCRATCH)
        _copia(b, P['cond2'], P['inv'], tmp)

        def es_pad():
            _copia(b, P['pidx'], P['pos'], tmp)
            _resta(b, P['pidx'], contrasena_len, tmp)
            _leer(b, P['PAD'], P['pidx'], P['val'], RPAD, tmp)
            _escribir(b, dst, P['pos'], P['val'], R, tmp)
        b.if_(P['cond2'], es_pad)
        b.add(P['pos'], 1)
        b.sub(P['rest'], 1)
    b.while_(P['rest'], paso)
    return disposicion_pad(work)


def _plan_clave_objeto(work, aes=False, msg_cap=32):
    P = _plan_md5(work)
    P.arr('msg', msg_cap, limpiar=False, rail=True)
    P.c('mlen')
    P.c('c11')
    return P


def disposicion_clave_objeto(work=0, aes=False, msg_cap=32):
    P = _plan_clave_objeto(work, aes=aes, msg_cap=msg_cap)
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'msg': P['msg'], 'mlen': P['mlen']}


TAMANO_TRABAJO_CLAVE_OBJETO = disposicion_clave_objeto(0)['TAM_TRABAJO']


def _num_bytes_en(b, P, val_celda, cuenta, msg, mlen):
    """Escribe ``cuenta`` bytes LE de ``val_celda`` al final de msg."""
    tmp = P['ctmp']
    ar = P.arit_cells
    Rmsg = P.rail('msg')
    for x in ar:
        b.clear(x)
    _copia(b, P['dqA'], val_celda, tmp)
    cur = P['dqA']
    for _ in range(cuenta):
        for x in ar:
            b.clear(x)
        q = P['dqB'] if cur == P['dqA'] else P['dqA']
        b.clear(P['z0'])
        indice.descomponer_pow2(b, anchor=ar[0], shift=8, val=cur,
                                q=q, rem=P['z0'], kcell=ar[1],
                                flag=ar[2], less=ar[3], ge=ar[4],
                                t1=ar[5], t2=ar[6], t3=ar[7], t4=ar[8])
        _escribir(b, msg, mlen, P['z0'], Rmsg, tmp)
        b.add(mlen, 1)
        cur = q


def emitir_clave_objeto_md5_bf(b, *, clave, clave_len, num, gen, dst,
                               out_len=None, aes=False, work,
                               tabla=True, **kw):
    """Algoritmo 1: clave por objeto de R2..R4 (MD5).

    MD5(clave[0..clave_len-1] || num(3 LE) || gen(2 LE) [|| 'sAlT' si aes]).
    ``num`` y ``gen`` son celdas con el número y generación del objeto;
    ``clave`` es la clave de fichero (``clave_len`` bytes, hasta 16).
    Escribe la digest de 16 bytes en ``dst``; si ``out_len`` no es None
    escribe allí ``min(clave_len + 5, 16)`` (longitud de la clave por objeto).
    Conserva las entradas.
    """
    _comprobar_bf(b)
    P = _plan_clave_objeto(work, aes=aes)
    if tabla:
        _init_tablas(b, P)
    _md5_limpiar(b, P)
    tmp = P['ctmp']
    R = P.R
    Rmsg = P.rail('msg')
    msg = P['msg']
    mlen = P['mlen']
    b.clear(mlen)
    # Copiar la clave.
    b.clear(P['pos'])
    b.copy(clave_len, P['rest'], tmp)

    def copia_clave():
        _leer(b, clave, P['pos'], P['val'], R, tmp)
        _escribir(b, msg, mlen, P['val'], Rmsg, tmp)
        b.add(P['pos'], 1)
        b.add(mlen, 1)
        b.sub(P['rest'], 1)
    b.while_(P['rest'], copia_clave)
    _copia(b, mlen, clave_len, tmp)
    _num_bytes_en(b, P, num, 3, msg, mlen)
    _num_bytes_en(b, P, gen, 2, msg, mlen)
    if aes:
        for ch in b'sAlT':
            _poner(b, P['z0'], ch)
            _escribir(b, msg, mlen, P['z0'], Rmsg, tmp)
            b.add(mlen, 1)
    _md5_hash(b, P, msg, mlen, dst)
    if out_len is not None:
        _poner(b, P['c11'], 11)
        for x in P.lt:
            b.clear(x)
        b.clear(P['f1'])
        _menor(b, clave_len, P['c11'], P['f1'], P)
        _copia(b, out_len, clave_len, tmp)
        b.add(out_len, 5)
        b.not_(P['f1'], P['f2'], tmp, SCRATCH)
        _copia(b, P['f3'], P['f2'], tmp)
        b.if_(P['f3'], lambda: _poner(b, out_len, 16))
    return disposicion_clave_objeto(work, aes=aes)


emitir_clave_objeto_bf = emitir_clave_objeto_md5_bf


def _plan_clave_pdf(work, id0_len, r, encrypt_metadata):
    P = _plan_md5(work)
    largo = 32 + 32 + 4 + int(id0_len) + (
        4 if (r >= 4 and not encrypt_metadata) else 0)
    P.arr('msg', largo, limpiar=False)
    P.arr('dig16', 16, limpiar=False)
    P.c('mlen')
    P.c('iter50')
    return P, largo


def disposicion_clave_pdf(work=0, id0_len=16, r=4,
                          encrypt_metadata=True):
    P, largo = _plan_clave_pdf(work, id0_len, r, encrypt_metadata)
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'msg': P['msg'], 'largo_msg': largo,
            'dig16': P['dig16'], 'mlen': P['mlen'],
            'iter50': P['iter50']}


def emitir_clave_pdf_r2_4_bf(b, *, padded, o, p_datos, id0, id0_len, r, n,
                             encrypt_metadata=False, dst, out_len=None,
                             work, tabla=True):
    """Algoritmo 2 (usuario) / base del 3 (propietario) para R2..R4.

    MD5(padded[32] || o[32] || p_datos[4 LE] || id0[id0_len]
        [|| ff ff ff ff si r>=4 y encrypt_metadata es False]).
    Si ``r >= 3`` itera 50 veces ``digest = MD5(digest[:n])``.
    Escribe los ``n`` bytes de clave en ``dst`` (buffer >= n celdas) y, si
    ``out_len`` no es None, escribe ``n`` allí.  ``p_datos`` lleva /P con
    signo en complemento a dos, 4 bytes little-endian.  Conserva entradas.
    """
    _comprobar_bf(b)
    r = int(r)
    n = int(n)
    id0_len = int(id0_len)
    if r not in (2, 3, 4):
        raise ValueError('r fuera de 2..4: %r' % (r,))
    if not (5 <= n <= 16):
        raise ValueError('n (longitud de clave) fuera de 5..16: %r' % (n,))
    if id0_len < 0:
        raise ValueError('id0_len negativo')
    P, largo = _plan_clave_pdf(work, id0_len, r, encrypt_metadata)
    if tabla:
        _init_tablas(b, P)
    _md5_limpiar(b, P)
    tmp = P['ctmp']
    msg = P['msg']
    dig = P['dig16']
    mlen = P['mlen']
    k = 0
    for i in range(32):
        _copia(b, msg + k, padded + i, tmp)
        k += 1
    for i in range(32):
        _copia(b, msg + k, o + i, tmp)
        k += 1
    for i in range(4):
        _copia(b, msg + k, p_datos + i, tmp)
        k += 1
    for i in range(id0_len):
        _copia(b, msg + k, id0 + i, tmp)
        k += 1
    if r >= 4 and not encrypt_metadata:
        for _ in range(4):
            _poner(b, msg + k, 0xFF)
            k += 1
    assert k == largo
    _poner(b, mlen, largo)
    _md5_hash(b, P, msg, mlen, dig)
    if r >= 3:
        _poner(b, mlen, n)
        b.clear(P['iter50'])
        b.set(P['iter50'], 50)

        def paso():
            _md5_hash(b, P, dig, mlen, dig)
            b.sub(P['iter50'], 1)
        b.while_(P['iter50'], paso)
    for i in range(n):
        _copia(b, dst + i, dig + i, tmp)
    if out_len is not None:
        _poner(b, out_len, n)
    return disposicion_clave_pdf(work, id0_len, r, encrypt_metadata)


def disposicion_clave_usuario(work=0, id0_len=16, r=4,
                              encrypt_metadata=True):
    Ppad = _plan_pad(work)
    tpad = Ppad.tam
    md5work = work + tpad
    P, largo = _plan_clave_pdf(md5work, id0_len, r, encrypt_metadata)
    tpdf = P.tam
    padbuf = md5work + tpdf
    return {'work': work, 'TAM_TRABAJO': tpad + tpdf + 32,
            'pad_work': work, 'md5_work': md5work,
            'padded': padbuf, 'largo_msg': largo,
            'clave': P['dig16'], 'iter50': P['iter50']}


def emitir_clave_usuario_r2_4_bf(b, *, contrasena, contrasena_len, o,
                                 p_datos, id0, id0_len, r, n,
                                 encrypt_metadata=False, dst, out_len=None,
                                 work, tabla=True):
    """Algoritmo 2 completo: rellena la contraseña y deriva la clave.

    Emite el relleno PAD (32 bytes) y ``emitir_clave_pdf_r2_4_bf`` sobre el
    resultado; devuelve la disposición combinada.
    """
    _comprobar_bf(b)
    disp = disposicion_clave_usuario(work, id0_len, r, encrypt_metadata)
    emitir_pad_contrasena_r2_4_bf(
        b, contrasena=contrasena, contrasena_len=contrasena_len,
        dst=disp['padded'], work=disp['pad_work'], tabla=tabla)
    emitir_clave_pdf_r2_4_bf(
        b, padded=disp['padded'], o=o, p_datos=p_datos, id0=id0,
        id0_len=id0_len, r=r, n=n, encrypt_metadata=encrypt_metadata,
        dst=dst, out_len=out_len, work=disp['md5_work'], tabla=tabla)
    return disp


def _plan_clave_propietario(work, id0_len, r, encrypt_metadata):
    tpad = TAMANO_TRABAJO_PAD
    md5work = work + tpad
    P = _plan_md5(md5work)
    largo = max(32, 32 + 32 + 4 + int(id0_len) + (
        4 if (r >= 4 and not encrypt_metadata) else 0))
    P.arr('pad_prop', 32, limpiar=False)
    P.arr('dig16', 16, limpiar=False)
    P.arr('upad', 32, limpiar=False)
    P.arr('kround', 16, limpiar=False)
    P.arr('msg', largo, limpiar=False)
    for n in ('mlen', 'iter50', 'rest_rc4', 'k_act', 'len_n', 'len_16',
              'len_32', 'out_rc4'):
        P.c(n)
    rc4work = md5work + P.tam
    return P, tpad, md5work, rc4work, largo


def disposicion_clave_propietario(work=0, id0_len=16, r=4,
                                  encrypt_metadata=True):
    P, tpad, md5work, rc4work, largo = _plan_clave_propietario(
        work, id0_len, r, encrypt_metadata)
    return {'work': work, 'TAM_TRABAJO': tpad + P.tam + TAMANO_TRABAJO_RC4,
            'pad_work': work, 'md5_work': md5work,
            'rc4_work': rc4work, 'largo_msg': largo,
            'clave_owner': P['dig16'], 'upad': P['upad'],
            'iter50': P['iter50'], 'rc4_out': P['out_rc4']}


def emitir_clave_propietario_r2_4_bf(b, *, contrasena, contrasena_len, o,
                                      p_datos, id0, id0_len, r, n,
                                      encrypt_metadata=False, dst,
                                      out_len=None, work, tabla=True):
    """Algoritmo 3 completo: clave de fichero desde contraseña de propietario.

    1. Rellena la contraseña (PAD) y calcula ``MD5(padded)``; si ``r >= 3``
       itera 50 veces ``MD5(digest)`` sobre los 16 bytes completos.
    2. Descifra ``/O`` (32 bytes) con la clave de propietario (RC4; en R3/R4
       con 20 rondas, claves ``clave_owner ^ i`` para i=19..1 y luego i=0).
    3. Deriva la clave de fichero con algoritmo 2 sobre el resultado
       (``usuario_pad + O + P + ID`` y, si ``r >= 3``, 50 iteraciones sobre
       los ``n`` primeros bytes).
    Escribe ``n`` bytes en ``dst`` y, si ``out_len`` no es None, ``n`` allí.
    """
    _comprobar_bf(b)
    r = int(r)
    n = int(n)
    id0_len = int(id0_len)
    if r not in (2, 3, 4):
        raise ValueError('r fuera de 2..4: %r' % (r,))
    if not (5 <= n <= 16):
        raise ValueError('n fuera de 5..16: %r' % (n,))
    P, tpad, md5work, rc4work, largo = _plan_clave_propietario(
        work, id0_len, r, encrypt_metadata)
    tmp = P['ctmp']
    # 1. Relleno de la contraseña de propietario -> pad_prop.
    emitir_pad_contrasena_r2_4_bf(
        b, contrasena=contrasena, contrasena_len=contrasena_len,
        dst=P['pad_prop'], work=work, tabla=tabla)
    if tabla:
        _init_tablas(b, P)
    _md5_limpiar(b, P)
    _poner(b, P['mlen'], 32)
    _md5_hash(b, P, P['pad_prop'], P['mlen'], P['dig16'])
    if r >= 3:
        _poner(b, P['mlen'], 16)
        b.clear(P['iter50'])
        b.set(P['iter50'], 50)

        def paso_digest():
            _md5_hash(b, P, P['dig16'], P['mlen'], P['dig16'])
            b.sub(P['iter50'], 1)
        b.while_(P['iter50'], paso_digest)
    # 2. upad = O descifrado con la clave de propietario.
    _poner(b, P['ctmp'], 0)
    for i in range(32):
        _copia(b, P['upad'] + i, o + i, tmp)
    _poner(b, P['len_n'], n)
    _poner(b, P['len_16'], 16)
    _poner(b, P['len_32'], 32)
    _poner(b, P['out_rc4'], 0)
    if tabla:
        emitir_tablas_rc4_bf(b, work=rc4work)

    def rc4_upad(clave_rc4, clave_len):
        emitir_rc4_bf(b, clave=clave_rc4, clave_len=clave_len,
                      src=P['upad'], dst=P['upad'], src_len=P['len_32'],
                      out_len=P['out_rc4'], work=rc4work, tabla=False)

    if r == 2:
        rc4_upad(P['dig16'], P['len_n'])
    else:
        _poner(b, P['k_act'], 19)
        b.clear(P['rest_rc4'])
        b.set(P['rest_rc4'], 20)

        def ronda_rc4():
            op = P.op_cells
            for j in range(n):
                _op_byte(b, P, 'XOR16', P['dig16'] + j, P['k_act'],
                         P['kround'] + j, op)
            rc4_upad(P['kround'], P['len_n'])
            b.sub(P['k_act'], 1)
            b.sub(P['rest_rc4'], 1)
        b.while_(P['rest_rc4'], ronda_rc4)
    # 3. Clave de fichero algoritmo 2 sobre upad + O + P + ID.
    _poner(b, P['ctmp'], 0)
    msg = P['msg']
    k = 0
    for i in range(32):
        _copia(b, msg + k, P['upad'] + i, tmp)
        k += 1
    for i in range(32):
        _copia(b, msg + k, o + i, tmp)
        k += 1
    for i in range(4):
        _copia(b, msg + k, p_datos + i, tmp)
        k += 1
    for i in range(id0_len):
        _copia(b, msg + k, id0 + i, tmp)
        k += 1
    if r >= 4 and not encrypt_metadata:
        for _ in range(4):
            _poner(b, msg + k, 0xFF)
            k += 1
    _poner(b, P['mlen'], k)
    _md5_hash(b, P, msg, P['mlen'], P['dig16'])
    if r >= 3:
        _poner(b, P['mlen'], n)
        b.clear(P['iter50'])
        b.set(P['iter50'], 50)

        def paso_clave():
            _md5_hash(b, P, P['dig16'], P['mlen'], P['dig16'])
            b.sub(P['iter50'], 1)
        b.while_(P['iter50'], paso_clave)
    for i in range(n):
        _copia(b, dst + i, P['dig16'] + i, tmp)
    if out_len is not None:
        _poner(b, out_len, n)
    return disposicion_clave_propietario(work, id0_len, r,
                                         encrypt_metadata)


def _plan_verificar_u(work, id0_len, r):
    P = _plan_md5(work)
    largo = 32 + (int(id0_len) if r >= 3 else 0)
    P.arr('msg', max(32, largo), limpiar=False)
    P.arr('dig16', 16, limpiar=False)
    P.arr('res', 32, limpiar=False, rail=True)
    P.arr('kround', 16, limpiar=False)
    for n in ('mlen', 'len_n', 'len_16', 'len_32', 'out_rc4', 'rest_rc4',
              'k_act', 'cmp_idx', 'cmp_rest', 'mismatch'):
        P.c(n)
    rc4work = work + P.tam
    return P, rc4work


def disposicion_verificar_u(work=0, id0_len=16, r=4):
    P, rc4work = _plan_verificar_u(work, id0_len, r)
    return {'work': work, 'TAM_TRABAJO': P.tam + TAMANO_TRABAJO_RC4,
            'md5_work': work, 'rc4_work': rc4work,
            'res': P['res'], 'len_n': P['len_n']}


def emitir_calcular_u_r2_4_bf(b, *, clave, clave_len, id0, id0_len, r,
                              dst32, work, tabla=True):
    """Calcula los bytes esperados de /U (algoritmo 4/5) en ``dst32``.

    ``clave`` es la clave de fichero (``clave_len`` es una celda con su
    longitud n, 5..16; se lee como byte en operaciones XOR si ``r >= 3``).
    R2: RC4(PAD, clave) (32 bytes).  R3/R4: RC4(MD5(PAD||ID)[0..15], clave)
    seguido de 19 rondas RC4 con clave^1, ..., clave^19 (16 bytes; el resto
    hasta 32 es irrelevante y se deja como estaba).  ``dst32`` es un buffer
    contiguo de 32 celdas.
    """
    _comprobar_bf(b)
    r = int(r)
    id0_len = int(id0_len)
    P = _plan_md5(work)
    P.arr('msg', max(32, 32 + id0_len), limpiar=False)
    P.arr('dig16', 16, limpiar=False)
    P.arr('res', 32, limpiar=False, rail=True)
    P.arr('kround', 16, limpiar=False)
    for n in ('mlen', 'len_16', 'len_32', 'out_rc4', 'rest_rc4', 'k_act'):
        P.c(n)
    rc4work = work + P.tam
    if tabla:
        _init_tablas(b, P)
    _md5_limpiar(b, P)
    tmp = P['ctmp']
    _poner(b, P['len_16'], 16)
    _poner(b, P['len_32'], 32)
    _poner(b, P['out_rc4'], 0)
    if tabla:
        emitir_tablas_rc4_bf(b, work=rc4work)
    if r == 2:
        for i in range(32):
            _poner(b, P['res'] + i, _PAD[i])
        emitir_rc4_bf(b, clave=clave, clave_len=clave_len,
                      src=P['res'], dst=P['res'], src_len=P['len_32'],
                      out_len=P['out_rc4'], work=rc4work, tabla=False)
        for i in range(32):
            _copia(b, dst32 + i, P['res'] + i, tmp)
    else:
        for i in range(32):
            _poner(b, P['msg'] + i, _PAD[i])
        for i in range(id0_len):
            _copia(b, P['msg'] + 32 + i, id0 + i, tmp)
        _poner(b, P['mlen'], 32 + id0_len)
        _poner(b, P['ctmp'], 0)
        _md5_hash(b, P, P['msg'], P['mlen'], P['dig16'])
        for i in range(16):
            _copia(b, P['res'] + i, P['dig16'] + i, tmp)
        emitir_rc4_bf(b, clave=clave, clave_len=clave_len,
                      src=P['res'], dst=P['res'], src_len=P['len_16'],
                      out_len=P['out_rc4'], work=rc4work, tabla=False)
        _poner(b, P['k_act'], 1)
        b.clear(P['rest_rc4'])
        b.set(P['rest_rc4'], 19)
        # Longitud de clave para las rondas: el byte de clave_len se copia a
        # un contador interno de RC4; RC4 indexa la clave con clave_len.
        def ronda():
            op = P.op_cells
            # n = valor de clave_len (<=16): se usa directamente como celda
            # de longitud para el XOR byte a byte con k_act.
            # Para cada byte de la clave hacemos clave[j] ^ k_act:
            # el bucle interno se emite una vez; como n es dinámico, se
            # recorre con un contador de 16 y se corta con una comparación.
            # Simplificación: se XOR-ean los 16 bytes del buffer kround;
            # RC4 solo usa los primeros clave_len bytes, así que los bytes
            # más allá de n no importan.
            for j in range(16):
                _op_byte(b, P, 'XOR16', clave + j, P['k_act'],
                         P['kround'] + j, op)
            emitir_rc4_bf(b, clave=P['kround'], clave_len=clave_len,
                          src=P['res'], dst=P['res'],
                          src_len=P['len_16'], out_len=P['out_rc4'],
                          work=rc4work, tabla=False)
            b.add(P['k_act'], 1)
            b.sub(P['rest_rc4'], 1)
        b.while_(P['rest_rc4'], ronda)
        for i in range(16):
            _copia(b, dst32 + i, P['res'] + i, tmp)
    return {'work': work, 'TAM_TRABAJO': P.tam + TAMANO_TRABAJO_RC4,
            'rc4_work': rc4work, 'res': P['res']}


emitir_calcular_u_bf = emitir_calcular_u_r2_4_bf


def _plan_verificar_u_comp(work, id0_len, r):
    P = _plan_md5(work)
    largo = 32 + (int(id0_len) if r >= 3 else 0)
    P.arr('msg', max(32, largo), limpiar=False)
    P.arr('dig16', 16, limpiar=False)
    P.arr('res', 32, limpiar=False, rail=True)
    P.arr('kround', 16, limpiar=False)
    for n in ('mlen', 'len_16', 'len_32', 'out_rc4', 'rest_rc4', 'k_act',
              'cmp_idx', 'cmp_rest', 'mismatch'):
        P.c(n)
    rc4work = work + P.tam
    return P, rc4work


def disposicion_verificar_u_comp(work=0, id0_len=16, r=4):
    P, rc4work = _plan_verificar_u_comp(work, id0_len, r)
    return {'work': work, 'TAM_TRABAJO': P.tam + TAMANO_TRABAJO_RC4,
            'md5_work': work, 'rc4_work': rc4work}


def emitir_verificar_u_r2_4_bf(b, *, clave, clave_len, u, id0, id0_len, r,
                               salida, work, tabla=True):
    """Verifica /U contra la clave candidata: escribe 1 (válida) o 0 en ``salida``.

    Calcula los bytes esperados (algoritmo 4/5) y compara los primeros 32
    (R2) o 16 (R3/R4) con ``u``.  Conserva ``clave``, ``u`` y ``clave_len``;
    ``salida`` es una celda.
    """
    _comprobar_bf(b)
    r = int(r)
    id0_len = int(id0_len)
    P, rc4work = _plan_verificar_u_comp(work, id0_len, r)
    if tabla:
        _init_tablas(b, P)
    _md5_limpiar(b, P)
    tmp = P['ctmp']
    _poner(b, P['len_16'], 16)
    _poner(b, P['len_32'], 32)
    _poner(b, P['out_rc4'], 0)
    if tabla:
        emitir_tablas_rc4_bf(b, work=rc4work)
    if r == 2:
        for i in range(32):
            _poner(b, P['res'] + i, _PAD[i])
        emitir_rc4_bf(b, clave=clave, clave_len=clave_len,
                      src=P['res'], dst=P['res'], src_len=P['len_32'],
                      out_len=P['out_rc4'], work=rc4work, tabla=False)
        cuenta = 32
    else:
        for i in range(32):
            _poner(b, P['msg'] + i, _PAD[i])
        for i in range(id0_len):
            _copia(b, P['msg'] + 32 + i, id0 + i, tmp)
        _poner(b, P['mlen'], 32 + id0_len)
        _poner(b, P['ctmp'], 0)
        _md5_hash(b, P, P['msg'], P['mlen'], P['dig16'])
        for i in range(16):
            _copia(b, P['res'] + i, P['dig16'] + i, tmp)
        emitir_rc4_bf(b, clave=clave, clave_len=clave_len,
                      src=P['res'], dst=P['res'], src_len=P['len_16'],
                      out_len=P['out_rc4'], work=rc4work, tabla=False)
        _poner(b, P['k_act'], 1)
        b.clear(P['rest_rc4'])
        b.set(P['rest_rc4'], 19)

        def ronda():
            op = P.op_cells
            for j in range(16):
                _op_byte(b, P, 'XOR16', clave + j, P['k_act'],
                         P['kround'] + j, op)
            emitir_rc4_bf(b, clave=P['kround'], clave_len=clave_len,
                          src=P['res'], dst=P['res'],
                          src_len=P['len_16'], out_len=P['out_rc4'],
                          work=rc4work, tabla=False)
            b.add(P['k_act'], 1)
            b.sub(P['rest_rc4'], 1)
        b.while_(P['rest_rc4'], ronda)
        cuenta = 16
    # Compara res[0..cuenta-1] con u[0..cuenta-1].
    _poner(b, P['mismatch'], 0)
    b.clear(P['cmp_idx'])
    b.set(P['cmp_rest'], cuenta)
    Rres = P.rail('res')
    op = P.op_cells
    b.clear(P['ctmp'])
    b.clear(P['z3'])

    def compara_byte():
        _leer(b, P['res'], P['cmp_idx'], P['z0'], Rres, tmp)
        _leer(b, u, P['cmp_idx'], P['z1'], P.R, tmp)
        _op_byte(b, P, 'XOR16', P['z0'], P['z1'], P['z2'], op)
        b.is_zero(P['z2'], P['z3'], tmp, SCRATCH)
        # z3 = 1 si iguales; si no, mismatch = 1
        # reutilizamos P['f1'] (md5 scalar)
        b.not_(P['z3'], P['f1'], tmp, SCRATCH)
        _copia(b, P['f2'], P['f1'], tmp)

        def marca():
            _poner(b, P['mismatch'], 1)
        b.if_(P['f2'], marca)
        b.add(P['cmp_idx'], 1)
        b.sub(P['cmp_rest'], 1)
    b.while_(P['cmp_rest'], compara_byte)
    b.is_zero(P['mismatch'], salida, tmp, SCRATCH)
    return {'work': work, 'TAM_TRABAJO': P.tam + TAMANO_TRABAJO_RC4,
            'rc4_work': rc4work}


# ---------------------------------------------------------------------------
# 4. Runtime BF de cifrado estándar R2..R4 (RC4): autenticación y descifrado
#    de objetos (cadenas, streams, ObjStm) sin Python en runtime.
# ---------------------------------------------------------------------------

LEYENDA_ECC = ('O', 'U', 'P', 'ID', 'cand', 'clave', 'obj_key',
               'len_n', 'len_zero', 'obj_key_len', 'tmp', 'buf')
CIFRADO_BF_CAP = 60_000
assert 20_000 + 90_000 < 112_000, 'zona BF de cifrado invade la cola'


class CifradoRuntimeBF:
    """Marco BF que autentica y descifra objetos de un PDF R2..R4 (RC4).

    Se construye con un ``cifrado.CifradoEstandar`` estático (diccionario
    /Encrypt ya resuelto, sin contraseña; ``cif.cif`` o ``cif``) y la base
    ``work`` de una zona lineal libre de la cinta (por defecto
    ``CIFRADO_BF_BASE`` = 20 000; ocupa ~26 000 celdas).  El programa BF que
    se emite con los métodos de abajo:

      - ``emitir_inicializacion_bf(b)``: escribe /O, /U, /P, /ID y celdas de
        longitud en la cinta (código BF con ``_poner``; ejecutar una vez al
        arrancar).  No autentica (la contraseña vive en la cinta).
      - ``emitir_autenticar_usuario_bf(b, contrasena=..., contrasena_len=...,
        salida=...)``: emite relleno PAD + algoritmo 2 + verificación /U;
        escribe 1/0 en ``salida`` y la clave candidata en ``clave`` (buffer
        de 16 bytes) si se pide.
      - ``emitir_autenticar_propietario_bf(...)``: algoritmo 3 + /U.
      - ``emitir_descifrar_objeto_bf(b, tipo='stream'|'cadena'|'objstm'|
        'xref', num=celda, gen=celda, src, src_len, dst, out_len,
        es_metadata=False)``: deriva la clave por objeto (algoritmo 1) y
        aplica RC4 sobre ``src[0..src_len-1]``; escribe ``dst`` y ``out_len``.
        Para ``tipo='xref'`` o método ``identity`` copia sin cifrar
        (los xref streams no van cifrados).  Para ObjStm se llama con el
        número/generación del ObjStm y el resultado (ya claro) es lo que se
        pasa a Flate: los objetos internos NO se descifran otra vez.
        Para cadenas se llama con el número/generación del objeto que las
        contiene; el diccionario /Encrypt queda excluido por el llamador.
      - ``emitir_descifrar_cadena_bf`` / ``emitir_descifrar_objstm_bf``:
        alias con ``tipo`` fijo.
      - ``plan_bf()``: resumen (revisión, n, métodos, TAM, celdas, soporte
        BF real; zona ``aes`` cuando el método es AES-128).  Un método no
        emitido (AES-256/R5/R6) lanza ``NotImplementedError`` al construir.

    Limitaciones de este marco:
      * Emite RC4/Identity y AES-128-CBC/PKCS#7 (AESV2) de R2..R4.
        AES-256-CBC/PKCS#7 y AES-256-CBC sin relleno (/UE,/OE) tienen
        emisor BF validado, pero R5/R6 no se conectan en este runtime
        porque faltan SHA-256/384/512 y AES-128-CBC de cifrado (bucle 2.B);
        ver ``PENDIENTES``.
      * Cada método emite sus propias tablas e inicializaciones; llamar a
        muchos métodos distintos en un mismo programa duplica código.  Para
        un lector real conviene emitir solo el camino de autenticación que
        use el visor (usuario o propietario) y reutilizar la clave de fichero
        en ``clave`` para todos los objetos.
      * Los buffers ``src``/``dst``/``salida``/``num``/``gen`` los reserva
        el llamador fuera de la zona ``work`` (en la región lineal del
        lector); ``num`` y ``gen`` son celdas con enteros.
      * ``emitir_autenticar_*`` con ``r>=3`` XOR-ea 16 bytes de la clave;
        ``cand`` tiene 16 celdas puestas a cero en la inicialización, así que
        los bytes más allá de n son 0 e inocuos para RC4 (que usa clave_len=n).
    """

    def __init__(self, cif, work=20_000):
        self.cif = cif
        self.id0 = bytes(getattr(cif, 'id0', b'') or b'')
        self.r = int(cif.r)
        self.n = int(cif.longitud_bits) // 8 if cif.r <= 4 else 32
        self.encrypt_metadata = bool(cif.encrypt_metadata)
        self.metodo_cadenas = cif.metodo_cadenas
        self.metodo_streams = cif.metodo_streams
        self.p = int(cif.p)
        self.o = bytes(cif.o)[:32]
        self.u = bytes(cif.u)[:32]
        self.id0_len = len(self.id0)
        if self.r not in (2, 3, 4):
            raise NotImplementedError(
                'CifradoRuntimeBF: solo R2..R4 por ahora (RC4/AES-128); R=%r '
                'necesita SHA-2/AES-256 en BF' % (self.r,))
        permitidos = (('identity', 'rc4') if self.r in (2, 3)
                      else ('identity', 'rc4', 'aes128'))
        for m in (self.metodo_cadenas, self.metodo_streams):
            if m not in permitidos:
                raise NotImplementedError(
                    'CifradoRuntimeBF: método %r aún sin emisor BF; use la '
                    'ruta Python (InterfazCifradoBF -> python)' % (m,))
        self.work = int(work)
        self._calcular_layout()

    @classmethod
    def desde_diccionario(cls, dic_encrypt, id0=b'', work=20_000):
        import cifrado as _cif
        cif = _cif.CifradoEstandar(dic_encrypt, id0=id0)
        return cls(cif, work=work)

    def _calcular_layout(self):
        p = self.work
        em = self.encrypt_metadata
        r = self.r
        idl = self.id0_len
        self.user_work = p
        self.TAM_USER = disposicion_clave_usuario(0, idl, r, em)['TAM_TRABAJO']
        p += self.TAM_USER
        self.verif_work = p
        self.TAM_VERIF = disposicion_verificar_u_comp(0, idl, r)['TAM_TRABAJO']
        p += self.TAM_VERIF
        self.owner_work = p
        self.TAM_OWNER = disposicion_clave_propietario(0, idl, r, em)[
            'TAM_TRABAJO']
        p += self.TAM_OWNER
        self.verif2_work = p
        p += self.TAM_VERIF
        self.obj_work = p
        self.TAM_OBJ = TAMANO_TRABAJO_CLAVE_OBJETO
        p += self.TAM_OBJ
        self.rc4_work = p
        self.TAM_RC4 = TAMANO_TRABAJO_RC4
        p += self.TAM_RC4
        self.aes_work = None
        self.TAM_AES = 0
        if 'aes128' in (self.metodo_cadenas, self.metodo_streams):
            self.aes_work = p
            self.TAM_AES = TAMANO_TRABAJO_AES128
            p += self.TAM_AES
        self.O = p
        p += 32
        self.U = p
        p += 32
        self.P = p
        p += 4
        self.ID = p
        p += idl
        self.cand = p
        p += 16
        self.clave = p
        p += 16
        self.obj_key = p
        p += 16
        self.len_n = p
        self.len_zero = p + 1
        self.obj_key_len = p + 2
        self.tmp = p + 3
        p += 4
        # Buffer contiguo para el hook de Parser (descifrado in-place de un
        # stream): rail de 8 celdas + buffer de CIFRADO_BF_CAP bytes + celdas
        # de contabilidad del bucle de copia desde/hacia la arena del PDF.
        self.Rbuf = p
        p += 8
        self.buf = p
        p += CIFRADO_BF_CAP
        for n in ('h_idx', 'h_pdfoff', 'h_rem', 'h_byte', 'h_gen0',
                  'h_outlen', 'h_tmp3', 'h_tmp4', 'h_num', 'h_gen',
                  'h_len'):
            setattr(self, n, p)
            p += 1
        self.TAM_TRABAJO = p - self.work
        for k in LEYENDA_ECC:
            setattr(self, k, getattr(self, k, None))

    def plan_bf(self):
        return {
            'r': self.r, 'n': self.n,
            'metodo_cadenas': self.metodo_cadenas,
            'metodo_streams': self.metodo_streams,
            'soporta_bf': True,
            'work': self.work, 'TAM_TRABAJO': self.TAM_TRABAJO,
            'zonas': {'user': self.user_work, 'verif': self.verif_work,
                      'owner': self.owner_work, 'verif2': self.verif2_work,
                      'obj': self.obj_work, 'rc4': self.rc4_work,
                      **({'aes': self.aes_work} if self.aes_work is not None
                         else {})},
            'buffers': {'O': self.O, 'U': self.U, 'P': self.P,
                        'ID': self.ID, 'cand': self.cand,
                        'clave': self.clave, 'obj_key': self.obj_key,
                        'len_n': self.len_n, 'len_zero': self.len_zero,
                        'obj_key_len': self.obj_key_len, 'tmp': self.tmp},
        }

    def emitir_inicializacion_bf(self, b):
        """Escribe /O, /U, /P, /ID y celdas de apoyo en la cinta (BF)."""
        _comprobar_bf(b)
        for i in range(32):
            _poner(b, self.O + i, self.o[i] if i < len(self.o) else 0)
            _poner(b, self.U + i, self.u[i] if i < len(self.u) else 0)
        p4 = (self.p & 0xFFFFFFFF).to_bytes(4, 'little')
        for i in range(4):
            _poner(b, self.P + i, p4[i])
        for i in range(self.id0_len):
            _poner(b, self.ID + i, self.id0[i])
        for i in range(16):
            _poner(b, self.cand + i, 0)
            _poner(b, self.clave + i, 0)
            _poner(b, self.obj_key + i, 0)
        _poner(b, self.len_n, self.n)
        _poner(b, self.len_zero, 0)
        _poner(b, self.obj_key_len, 0)
        _poner(b, self.tmp, 0)
        for n in ('h_idx', 'h_pdfoff', 'h_rem', 'h_byte', 'h_gen0',
                  'h_outlen', 'h_tmp3', 'h_tmp4', 'h_num', 'h_gen',
                  'h_len'):
            _poner(b, getattr(self, n), 0)
        for i in range(8):
            _poner(b, self.Rbuf + i, 0)
        return self.plan_bf()

    def emitir_autenticar_usuario_bf(self, b, *, contrasena, contrasena_len,
                                     salida, clave_salida=None,
                                     tabla=True):
        """Clave de usuario (algoritmo 2) + verificación /U -> ``salida``.

        Si ``clave_salida`` no es None copia allí los n bytes de la clave
        candidata (usualmente ``self.clave``).
        """
        _comprobar_bf(b)
        if clave_salida is None:
            clave_salida = self.clave
        emitir_clave_usuario_r2_4_bf(
            b, contrasena=contrasena, contrasena_len=contrasena_len,
            o=self.O, p_datos=self.P, id0=self.ID, id0_len=self.id0_len,
            r=self.r, n=self.n, encrypt_metadata=self.encrypt_metadata,
            dst=self.cand, work=self.user_work, tabla=tabla)
        emitir_verificar_u_r2_4_bf(
            b, clave=self.cand, clave_len=self.len_n, u=self.U,
            id0=self.ID, id0_len=self.id0_len, r=self.r, salida=salida,
            work=self.verif_work, tabla=tabla)
        for i in range(self.n):
            _copia(b, clave_salida + i, self.cand + i, self.tmp)
        return self.plan_bf()

    def emitir_autenticar_propietario_bf(self, b, *, contrasena,
                                         contrasena_len, salida,
                                         clave_salida=None, tabla=True):
        """Clave de propietario (algoritmo 3) + verificación /U."""
        _comprobar_bf(b)
        if clave_salida is None:
            clave_salida = self.clave
        emitir_clave_propietario_r2_4_bf(
            b, contrasena=contrasena, contrasena_len=contrasena_len,
            o=self.O, p_datos=self.P, id0=self.ID, id0_len=self.id0_len,
            r=self.r, n=self.n, encrypt_metadata=self.encrypt_metadata,
            dst=self.cand, work=self.owner_work, tabla=tabla)
        emitir_verificar_u_r2_4_bf(
            b, clave=self.cand, clave_len=self.len_n, u=self.U,
            id0=self.ID, id0_len=self.id0_len, r=self.r, salida=salida,
            work=self.verif2_work, tabla=tabla)
        for i in range(self.n):
            _copia(b, clave_salida + i, self.cand + i, self.tmp)
        return self.plan_bf()

    def emitir_descifrar_objeto_bf(self, b, *, tipo='stream', num, gen, src,
                                   src_len, dst, out_len, es_metadata=False,
                                   clave=None, tabla=True):
        """Deriva la clave del objeto y descifra (RC4/Identity) ``src``."""
        _comprobar_bf(b)
        if clave is None:
            clave = self.clave
        if tipo == 'xref':
            metodo = 'identity'
        elif tipo == 'stream' or tipo == 'objstm':
            metodo = self.metodo_streams
        elif tipo == 'cadena':
            metodo = self.metodo_cadenas
        else:
            raise ValueError('tipo de objeto desconocido: %r' % (tipo,))
        if es_metadata and not self.encrypt_metadata:
            metodo = 'identity'
        if metodo == 'identity':
            return emitir_rc4_bf(
                b, clave=self.obj_key, clave_len=self.len_zero, src=src,
                dst=dst, src_len=src_len, out_len=out_len,
                work=self.rc4_work, tabla=tabla)
        if metodo == 'aes128':
            emitir_clave_objeto_md5_bf(
                b, clave=clave, clave_len=self.len_n, num=num, gen=gen,
                dst=self.obj_key, out_len=self.obj_key_len, aes=True,
                work=self.obj_work, tabla=tabla)
            return emitir_aes128_cbc_pkcs7_bf(
                b, clave=self.obj_key, clave_len=self.obj_key_len,
                src=src, dst=dst, src_len=src_len, out_len=out_len,
                work=self.aes_work, tabla=tabla)
        if metodo != 'rc4':
            raise NotImplementedError(
                'método %r: emisor BF no disponible todavía (AES-256); '
                'use la ruta Python' % (metodo,))
        emitir_clave_objeto_md5_bf(
            b, clave=clave, clave_len=self.len_n, num=num, gen=gen,
            dst=self.obj_key, out_len=self.obj_key_len, aes=False,
            work=self.obj_work, tabla=tabla)
        return emitir_rc4_bf(
            b, clave=self.obj_key, clave_len=self.obj_key_len, src=src,
            dst=dst, src_len=src_len, out_len=out_len, work=self.rc4_work,
            tabla=tabla)

    def emitir_descifrar_stream_parser(self, parser, *, tipo='stream',
                                       num_nombre, dpos_nombre='ST_DPOS',
                                       len_nombre='ST_LEN', gen_nombre=None,
                                       es_metadata=False, clave=None,
                                       tabla=True):
        """Hook de Parser BF: descifra in-place un stream de la arena PDF.

        Copia ``len`` bytes desde la arena del PDF (``PDF_BASE + dpos``, con
        el byte guardado como valor+1) a ``self.buf`` (región lineal
        contigua), llama a ``emitir_descifrar_objeto_bf`` con
        ``num``/``gen`` (celdas del Parser; sin ``gen_nombre`` se usa 0) y
        devuelve los bytes cifrados/descifrados a la arena con valor+1, de
        modo que el resto del Parser (Flate o copia plana) no cambia.
        ``tipo`` es 'stream' (contenido/Form), 'objstm' (el stream ObjStm
        entero; sus objetos internos ya no se descifran), 'cadena' o 'xref'
        (sin cifrar).  Requiere que la longitud del stream no pase de
        ``CIFRADO_BF_CAP`` y que el Parser no use BFRANG (ventana parcial).
        """
        import inflate
        b = parser.b
        c = parser.c
        _comprobar_bf(b)
        if parser.cifrado_bf is not self:
            raise ValueError('el Parser no está conectado a este runtime')
        tmp = self.h_tmp3
        b.clear(tmp)
        # Copia arena -> buffer contiguo (bytes ya decodificados 0..255).
        # num/gen/longitud se copian una vez a celdas lineales junto al
        # buffer: así los emisores no pagan saltos BF enormes entre la
        # arena del Parser y la región lineal.
        _copia(b, self.h_num, c[num_nombre], tmp)
        if gen_nombre is not None:
            _copia(b, self.h_gen, c[gen_nombre], tmp)
        else:
            b.clear(self.h_gen)
        _copia(b, self.h_len, c[len_nombre], tmp)
        _copia(b, self.h_pdfoff, c[dpos_nombre], tmp)
        _copia(b, self.h_rem, c[len_nombre], tmp)
        b.clear(self.h_idx)

        def copia_in():
            _poner(b, self.h_byte, 0)
            inflate.leer_dinamico(b, PDF_BASE, self.h_pdfoff, self.h_byte,
                                  tmp)
            b.sub(self.h_byte, 1)
            _escribir(b, self.buf, self.h_idx, self.h_byte, self.Rbuf, tmp)
            b.add(self.h_idx, 1)
            b.add(self.h_pdfoff, 1)
            b.sub(self.h_rem, 1)
        b.while_(self.h_rem, copia_in)
        self.emitir_descifrar_objeto_bf(
            b, tipo=tipo, num=self.h_num, gen=self.h_gen,
            src=self.buf, src_len=self.h_len, dst=self.buf,
            out_len=self.h_outlen, es_metadata=es_metadata, clave=clave,
            tabla=tabla)
        # Copia buffer -> arena +1.  El texto claro puede ser más corto que
        # el cifrado (AES: IV de 16 B + relleno PKCS#7): se copian h_outlen
        # bytes y se actualiza la longitud que usará el resto del Parser.
        _copia(b, self.h_pdfoff, c[dpos_nombre], tmp)
        _copia(b, self.h_rem, self.h_outlen, tmp)
        _copia(b, c[len_nombre], self.h_outlen, tmp)
        b.clear(self.h_idx)

        def copia_out():
            _poner(b, self.h_byte, 0)
            _leer(b, self.buf, self.h_idx, self.h_byte, self.Rbuf, tmp)
            b.add(self.h_byte, 1)
            inflate.escribir_dinamico(b, PDF_BASE, self.h_pdfoff,
                                      self.h_byte, tmp)
            b.add(self.h_idx, 1)
            b.add(self.h_pdfoff, 1)
            b.sub(self.h_rem, 1)
        b.while_(self.h_rem, copia_out)
        return self.plan_bf()

    def emitir_descifrar_cadena_bf(self, b, **kw):
        kw['tipo'] = 'cadena'
        return self.emitir_descifrar_objeto_bf(b, **kw)

    def emitir_descifrar_stream_bf(self, b, **kw):
        kw['tipo'] = 'stream'
        return self.emitir_descifrar_objeto_bf(b, **kw)

    def emitir_descifrar_objstm_bf(self, b, **kw):
        kw['tipo'] = 'objstm'
        return self.emitir_descifrar_objeto_bf(b, **kw)


CIFRADO_BF_BASE = 20_000


# ---------------------------------------------------------------------------
# 5. Wrappers para InterfazCifradoBF (layout dict de cifrado.py).
# ---------------------------------------------------------------------------

def _opt_out(out_len):
    return None if not out_len else out_len


def interfaz_rc4(b, *, clave, clave_len, src, dst, src_len, out_len, work,
                 **kw):
    return emitir_rc4_bf(b, clave=clave, clave_len=clave_len, src=src,
                         dst=dst, src_len=src_len,
                         out_len=_opt_out(out_len), work=work)


def interfaz_md5(b, *, src, src_len, dst, work, out_len=None, **kw):
    return emitir_md5_bf(b, src=src, src_len=src_len, dst=dst, work=work,
                         out_len=_opt_out(out_len))


def interfaz_md5_iter50(b, *, src, src_len=None, dst, work, n=16,
                        out_len=None, **kw):
    return emitir_md5_iter50_bf(b, src=src, dst=dst, n=n, work=work,
                                out_len=_opt_out(out_len))


def interfaz_clave_objeto_md5(b, *, clave, clave_len, num, gen, dst,
                              out_len=None, aes=False, work, **kw):
    return emitir_clave_objeto_md5_bf(
        b, clave=clave, clave_len=clave_len, num=num, gen=gen, dst=dst,
        out_len=_opt_out(out_len), aes=bool(aes), work=work)


def interfaz_aes128_cbc_pkcs7(b, *, clave, clave_len=None, src, dst,
                              src_len, out_len, work, **kw):
    return emitir_aes128_cbc_pkcs7_bf(
        b, clave=clave, clave_len=clave_len, src=src, dst=dst,
        src_len=src_len, out_len=_opt_out(out_len), work=work)


def interfaz_aes256_cbc_pkcs7(b, *, clave, clave_len=None, src, dst,
                              src_len, out_len, work, **kw):
    return emitir_aes256_cbc_pkcs7_bf(
        b, clave=clave, clave_len=clave_len, src=src, dst=dst,
        src_len=src_len, out_len=_opt_out(out_len), work=work)


def interfaz_aes256_cbc_sin_relleno_bf(b, *, clave, clave_len=None, src,
                                       dst, src_len, out_len, work, **kw):
    return emitir_aes256_cbc_sin_relleno_bf(
        b, clave=clave, clave_len=clave_len, src=src, dst=dst,
        src_len=src_len, out_len=_opt_out(out_len), work=work)


EMISORES_BF = {
    'rc4': interfaz_rc4,
    'md5': interfaz_md5,
    'md5_iter50': interfaz_md5_iter50,
    'clave_objeto_md5': interfaz_clave_objeto_md5,
    'aes128_cbc_pkcs7': interfaz_aes128_cbc_pkcs7,
    'aes256_cbc_pkcs7': interfaz_aes256_cbc_pkcs7,
    'aes256_cbc_sin_relleno': interfaz_aes256_cbc_sin_relleno_bf,
}


# ---------------------------------------------------------------------------
# 6. SHA-256 / AES-128 / AES-256: arquitectura, tablas y estado.
# ---------------------------------------------------------------------------
# AES-128/AES-256 descifrado CBC ya está emitido más abajo (ver
# _plan_aes y _emitir_aes_cbc).  SHA-256/384/512 sigue sin emitir, así que
# R5/R6 quedan en la ruta Python.  Para SHA-2 se deja el plan y las tablas:
#   - constantes y tablas estándar listas para volcar a cinta con _poner/
#     _init_tabla, con el mismo formato de bytes que usan los emisores MD5;
#   - el plan exacto de emisión reutilizando este módulo (ver PENDIENTES).
#
# SHA-256: 64 rondas como el bucle runtime de MD5, con 8 palabras de estado
# (32 bytes), 16 palabras de mensaje circular (64 bytes), K[64] de 32 bits
# (256 bytes en la cinta), y helpers por bytes ya existentes:
#   - suma mod 2^32: _md5_add32/_md5_add32_const;
#   - XOR/AND/NOT/OR: _op_byte/_not_byte;
#   - rotaciones y desplazamientos por constante: _md5_rol32 y tablas
#     MUL2/DIV2 para sumas de 32 bits; añadir SHL/SHR constantes para
#     sigma0/sigma1 (2,6,7,11,13,17,18,22,25 y 3,10) o usar los mismos
#     bucles MUL2/DIV2.
#   - W[t] = sigma1(W[t-2]) + W[t-7] + sigma0(W[t-15]) + W[t-16]: 64 bytes
#     W[0..63] en cinta, índices modulo 16 con tablas XOR/mod4.
# Entrada: relleno 0x80 + ceros + longitud de 64 bits big-endian (bits).
# Salida: 32 bytes big-endian.
#
# SHA-384/512 (R6): misma estructura con palabras de 64 bits (8 bytes por
# palabra, 80 rondas, operaciones por byte con MUL2/DIV2 y carry de 8
# bytes); SHA-384 es SHA-512 con IV distinto y truncado a 48 bytes.
#
# AES-128/256 (CBC + PKCS#7): el estado es 16 bytes en orden de columna;
# tablas estándar a volcar: SBOX (256), INV_SBOX (256), RCON (16),
# MUL2/MUL3/MUL9/MUL11/MUL13/MUL14 (256 cada una para MixColumns/
# InvMixColumns).  Expansión de clave T (tablas T0..T3 e InvT0..InvT3 de
# 256 palabras de 32 bits = 1024 bytes cada una, como en cifrado.py) o
# AES por bytes con SBOX; key schedule: Nr=10 (AES-128, 176 bytes de claves
# redondas) o 14 (AES-256, 240 bytes).  Modos:
#   - aes128_cbc (sin relleno, bucle 2.B de R6): XOR bloque con clave
#     anterior (IV), InvShiftRows, InvSubBytes, InvMixColumns y AddRoundKey;
#   - aes256_cbc_sin_relleno (/UE,/OE con IV cero): AES-256 descifrado CBC
#     de 32 bytes;
#   - aes128_cbc_pkcs7 / aes256_cbc_pkcs7: IV = primeros 16 bytes del
#     objeto, descifrar bloques de 16 desde src+16, quitar PKCS#7 (validar
#     1..16 y restar); out_len = longitud sin relleno.
# Para el bucle 2.B de R6 hacen falta además SHA-256/384/512 y AES-128-CBC
# de 16 bloques con E[-1] <= ronda-32; el IV del bucle es E[:16] y se
# itera hasta el mínimo de 64 rondas.

SHA256_K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
    0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
    0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
    0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
    0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]
AES_SBOX = [
    0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b,
    0xfe, 0xd7, 0xab, 0x76, 0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0,
    0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0, 0xb7, 0xfd, 0x93, 0x26,
    0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
    0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2,
    0xeb, 0x27, 0xb2, 0x75, 0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0,
    0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84, 0x53, 0xd1, 0x00, 0xed,
    0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
    0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f,
    0x50, 0x3c, 0x9f, 0xa8, 0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5,
    0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2, 0xcd, 0x0c, 0x13, 0xec,
    0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
    0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14,
    0xde, 0x5e, 0x0b, 0xdb, 0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c,
    0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79, 0xe7, 0xc8, 0x37, 0x6d,
    0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
    0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f,
    0x4b, 0xbd, 0x8b, 0x8a, 0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e,
    0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e, 0xe1, 0xf8, 0x98, 0x11,
    0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
    0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f,
    0xb0, 0x54, 0xbb, 0x16,
]
AES_INV_SBOX = [0] * 256
for _i, _v in enumerate(AES_SBOX):
    AES_INV_SBOX[_v] = _i
AES_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36,
            0x6c, 0xd8, 0xab, 0x4d, 0x9a]


def _aes_mul_tabla(k):
    out = []
    for x in range(256):
        a, r = x, 0
        kk = k
        for _ in range(8):
            if kk & 1:
                r ^= a
            hi = a & 0x80
            a = (a << 1) & 0xFF
            if hi:
                a ^= 0x1B
            kk >>= 1
        out.append(r)
    return out


# Tablas de GF(2^8) para MixColumns/InvMixColumns (16 KiB en cinta si se
# emiten todas; también se pueden calcular con bucles MUL2 por byte).
AES_MUL2 = _aes_mul_tabla(2)
AES_MUL3 = _aes_mul_tabla(3)
AES_MUL9 = _aes_mul_tabla(9)
AES_MUL11 = _aes_mul_tabla(11)
AES_MUL13 = _aes_mul_tabla(13)
AES_MUL14 = _aes_mul_tabla(14)


# --- AES-128 / AES-256 (descifrado CBC por bytes, key schedule runtime) ---

def _plan_aes(work, nk=4):
    P = _Plan(work)
    datos = _data_byte()
    # Zona caliente compacta: tablas de bytes + arrays + temporales de
    # _op_byte juntos para que los saltos literales del BF no se disparen.
    P.tabla('HI', datos['HI'])
    nr = 10 if nk == 4 else 14
    P.arr('rk', 16 * (nr + 1) + (16 if nk == 8 else 0), limpiar=False,
          rail=True)
    P.arr('wtmp', 4, limpiar=True)
    P.arr('st', 16, limpiar=True)
    P.arr('tmp16', 16, limpiar=True)
    P.arr('tmpcol', 4, limpiar=True)
    P.arr('ct', 16, limpiar=True)
    P.arr('blk', 16, limpiar=True)
    P.arr('iv', 16, limpiar=True)
    P.tabla('LO', datos['LO'])
    P.tabla('NIB16', datos['NIB16'])
    P.tabla('XOR16', datos['XOR16'])
    P.tabla('AND16', datos['AND16'])
    _bop = P.arr('op', 12, limpiar=True)
    P.op_cells = [_bop + i for i in range(12)]
    P.lt = [P.c('lt%d' % i) for i in range(4)]
    for n in ('ctmp', 'pos', 'dpos', 'rem', 'ltflag', 'more', 'kidx',
              'kpos', 'kfin', 'round', 'idx', 'xbyte', 'acc', 'pad',
              'c1', 'c16', 'c17', 'v1', 'v2', 'v3', 'rc', 'outlen',
              'g', 'r'):
        P.c(n)
    P.tabla('RCON', [0] + list(AES_RCON))
    P.tabla('SBOX', AES_SBOX)
    P.tabla('INV_SBOX', AES_INV_SBOX)
    P.tabla('MUL9', AES_MUL9)
    P.tabla('MUL11', AES_MUL11)
    P.tabla('MUL13', AES_MUL13)
    P.tabla('MUL14', AES_MUL14)
    return P


def disposicion_aes(work=0, nk=4):
    P = _plan_aes(work, nk)
    return {'work': work, 'R': P.R, 'TAM_TRABAJO': P.tam,
            'rk': P['rk'], 'st': P['st'], 'ct': P['ct'], 'blk': P['blk'],
            'tablas': {n: P[n] for n, _b, _v in P.tablas}}


TAMANO_TRABAJO_AES128 = disposicion_aes(0, 4)['TAM_TRABAJO']
TAMANO_TRABAJO_AES256 = disposicion_aes(0, 8)['TAM_TRABAJO']


def _limpiar_aes(b, P):
    tablas = {nombre for nombre, _b, _v in P.tablas}
    for nombre, (base, n) in P.arrays.items():
        if nombre in tablas:
            continue
        for i in range(n):
            b.clear(base + i)
    for base in P.rails.values():
        for i in range(8):
            b.clear(base + i)
    for i in range(8):
        b.clear(P.R + i)
    for a in P.dir.values():
        b.clear(a)
    for a in P.lt:
        b.clear(a)
    for a in P.op_cells:
        b.clear(a)


def _aes_expandir_clave(b, P, clave, nk):
    """Expande ``clave`` (4*nk bytes) a ``rk`` (16*(nr+1) bytes) en BF.

    Bucle runtime por grupos de 4 palabras (10 grupos AES-128, 13 AES-256);
    el cuerpo se emite una sola vez para no inflar el BF.
    """
    nr = 10 if nk == 4 else 14
    rk = P['rk']
    RSK = P.rail('rk')
    RS = P.rail('SBOX')
    RRC = P.rail('RCON')
    tmp = P['ctmp']
    op = P.op_cells
    wtmp = P['wtmp']
    idx = P['idx']
    g = P['g']
    r = P['r']
    for j in range(4 * nk):
        _copia(b, rk + j, clave + j, tmp)

    def rk_leer(base_cell, delta, out):
        _copia(b, idx, base_cell, tmp)
        if delta > 0:
            b.add(idx, delta)
        elif delta < 0:
            b.sub(idx, -delta)
        _leer(b, rk, idx, out, RSK, tmp)

    def rk_escribir(base_cell, delta, val):
        _copia(b, idx, base_cell, tmp)
        if delta > 0:
            b.add(idx, delta)
        elif delta < 0:
            b.sub(idx, -delta)
        _escribir(b, rk, idx, val, RSK, tmp)

    def grupo(tipo):
        """Un grupo de 4 palabras: tipo 'rot' (i%nk==0), 'sub' (==4) o
        'norm'."""
        # Celda g = offset del destino.  Palabra k=0:
        if tipo == 'rot':
            # Lectura por SBOX de las 4 posiciones rotadas.
            for j, d in enumerate((-3, -2, -1, -4)):
                _copia(b, idx, g, tmp)
                b.sub(idx, -d)
                # leer rk[g+d] en acc y sustituir por SBOX
                _leer(b, rk, idx, P['acc'], RSK, tmp)
                _copia(b, idx, P['acc'], tmp)
                _leer(b, P['SBOX'], idx, wtmp + j, RS, tmp)
            # Cargar RCON[r] en rc y XOR en wtmp[0].
            _copia(b, idx, r, tmp)
            _leer(b, P['RCON'], idx, P['rc'], RRC, tmp)
            _op_byte(b, P, 'XOR16', wtmp, P['rc'], wtmp, op)
        elif tipo == 'sub':
            for j in range(4):
                rk_leer(g, -4 + j, P['acc'])
                _copia(b, idx, P['acc'], tmp)
                _leer(b, P['SBOX'], idx, wtmp + j, RS, tmp)
        else:
            for j in range(4):
                rk_leer(g, -4 + j, wtmp + j)
        # w[i] = w[i - 4*nk] ^ temp
        for j in range(4):
            rk_leer(g, -4 * nk + j, P['xbyte'])
            _op_byte(b, P, 'XOR16', P['xbyte'], wtmp + j, P['v1'], op)
            rk_escribir(g, j, P['v1'])
        # Palabras k=1..3: w[i] = w[i - 4*nk] ^ w[i-1]
        for k in range(1, 4):
            for j in range(4):
                rk_leer(g, 4 * k - 4 * nk + j, P['xbyte'])
                rk_leer(g, 4 * k - 4 + j, P['acc'])
                _op_byte(b, P, 'XOR16', P['xbyte'], P['acc'], P['v1'], op)
                rk_escribir(g, 4 * k + j, P['v1'])
        b.add(g, 16)

    if nk == 4:
        _poner(b, g, 16)
        _poner(b, r, 1)
        b.clear(P['round'])
        b.set(P['round'], 10)

        def grupo128():
            grupo('rot')
            b.add(r, 1)
            b.sub(P['round'], 1)
        b.while_(P['round'], grupo128)
    else:
        # AES-256: 13 grupos (q=2..14): rot,sub,rot,sub,...,sub,rot.
        _poner(b, g, 32)
        _poner(b, r, 1)
        b.clear(P['round'])
        b.set(P['round'], 6)

        def par256():
            grupo('rot')
            b.add(r, 1)
            grupo('sub')
            b.sub(P['round'], 1)
        b.while_(P['round'], par256)
        grupo('rot')


def _aes_add_round_key(b, P, kstart):
    """st[0..15] ^= rk[kstart..kstart+15]; kstart es una celda."""
    rk = P['rk']
    RSK = P.rail('rk')
    tmp = P['ctmp']
    op = P.op_cells
    st = P['st']
    _copia(b, P['kpos'], kstart, tmp)
    for j in range(16):
        _leer(b, rk, P['kpos'], P['xbyte'], RSK, tmp)
        _op_byte(b, P, 'XOR16', st + j, P['xbyte'], st + j, op)
        b.add(P['kpos'], 1)


def _aes_inv_shift_rows(b, P):
    tmp = P['ctmp']
    st = P['st']
    t16 = P['tmp16']
    for c in range(4):
        for row in range(4):
            dst = 4 * c + row
            src = 4 * ((c - row) % 4) + row
            _copia(b, t16 + dst, st + src, tmp)
    for j in range(16):
        _copia(b, st + j, t16 + j, tmp)


def _aes_inv_sub_bytes(b, P):
    tmp = P['ctmp']
    st = P['st']
    RINV = P.rail('INV_SBOX')
    for j in range(16):
        _copia(b, P['idx'], st + j, tmp)
        _leer(b, P['INV_SBOX'], P['idx'], st + j, RINV, tmp)


def _aes_inv_mix_columns(b, P):
    tmp = P['ctmp']
    st = P['st']
    tc = P['tmpcol']
    op = P.op_cells
    tabs = ('MUL14', 'MUL11', 'MUL13', 'MUL9')
    for c in range(4):
        for row in range(4):
            b.clear(P['acc'])
            for i in range(4):
                nombre = tabs[(i - row) % 4]
                _copia(b, P['idx'], st + 4 * c + i, tmp)
                _leer(b, P[nombre], P['idx'], P['xbyte'], P.rail(nombre),
                      tmp)
                if i == 0:
                    _copia(b, P['acc'], P['xbyte'], tmp)
                else:
                    _op_byte(b, P, 'XOR16', P['acc'], P['xbyte'],
                             P['acc'], op)
            _copia(b, tc + row, P['acc'], tmp)
        for row in range(4):
            _copia(b, st + 4 * c + row, tc + row, tmp)


def _aes_descifrar_bloque(b, P, nk):
    """Descifra un bloque AES: ct[0..15] -> blk[0..15] (clave en rk)."""
    nr = 10 if nk == 4 else 14
    tmp = P['ctmp']
    for j in range(16):
        _copia(b, P['st'] + j, P['ct'] + j, tmp)
    _poner(b, P['kfin'], 16 * nr)
    _aes_add_round_key(b, P, P['kfin'])
    b.clear(P['round'])
    b.set(P['round'], nr - 1)
    _poner(b, P['kidx'], 16 * (nr - 1))

    def ronda():
        _aes_inv_shift_rows(b, P)
        _aes_inv_sub_bytes(b, P)
        _aes_add_round_key(b, P, P['kidx'])
        _aes_inv_mix_columns(b, P)
        b.sub(P['kidx'], 16)
        b.sub(P['round'], 1)
    b.while_(P['round'], ronda)
    _aes_inv_shift_rows(b, P)
    _aes_inv_sub_bytes(b, P)
    _aes_add_round_key(b, P, P['kidx'])
    for j in range(16):
        _copia(b, P['blk'] + j, P['st'] + j, tmp)


def _emitir_aes_cbc(b, *, clave, src, dst, src_len, out_len, work, nk,
                    iv_en_src, quitar_pkcs7, tabla=True):
    _comprobar_bf(b)
    P = _plan_aes(work, nk)
    if tabla:
        _init_tablas(b, P)
    _limpiar_aes(b, P)
    tmp = P['ctmp']
    op = P.op_cells
    oc = out_len if out_len is not None else P['outlen']
    _poner(b, P['c16'], 16)
    _aes_expandir_clave(b, P, clave, nk)
    # IV y posición inicial del texto cifrado.
    if iv_en_src:
        _poner(b, P['kpos'], 0)
        for j in range(16):
            _leer(b, src, P['kpos'], P['iv'] + j, P.R, tmp)
            b.add(P['kpos'], 1)
        _poner(b, P['pos'], 16)
        _copia(b, P['rem'], src_len, tmp)
        b.clear(P['ltflag'])
        _menor(b, P['rem'], P['c16'], P['ltflag'], P)
        _copia(b, P['v1'], P['ltflag'], tmp)
        b.if_(P['v1'], lambda: b.clear(P['rem']))
        _copia(b, P['v2'], P['ltflag'], tmp)
        b.not_(P['v2'], P['v3'], tmp, SCRATCH)
        b.if_(P['v3'], lambda: b.sub(P['rem'], 16))
    else:
        for j in range(16):
            b.clear(P['iv'] + j)
        _poner(b, P['pos'], 0)
        _copia(b, P['rem'], src_len, tmp)
    b.clear(P['dpos'])

    def calc_more():
        b.clear(P['ltflag'])
        _menor(b, P['rem'], P['c16'], P['ltflag'], P)
        b.not_(P['ltflag'], P['more'], tmp, SCRATCH)
    # Si src_len < 16, rem puede ser 0; calc_more da 0.
    calc_more()

    def bloque():
        _copia(b, P['kpos'], P['pos'], tmp)
        for j in range(16):
            _leer(b, src, P['kpos'], P['ct'] + j, P.R, tmp)
            b.add(P['kpos'], 1)
        _aes_descifrar_bloque(b, P, nk)
        for j in range(16):
            _op_byte(b, P, 'XOR16', P['blk'] + j, P['iv'] + j,
                     P['xbyte'], op)
            _escribir(b, dst, P['dpos'], P['xbyte'], P.R, tmp)
            _copia(b, P['iv'] + j, P['ct'] + j, tmp)
            b.add(P['dpos'], 1)
        b.add(P['pos'], 16)
        b.sub(P['rem'], 16)
        calc_more()
    b.while_(P['more'], bloque)

    if quitar_pkcs7:
        b.is_zero(P['dpos'], P['v1'], tmp, SCRATCH)
        _copia(b, P['v2'], P['v1'], tmp)
        b.if_(P['v2'], lambda: b.clear(oc))
        b.not_(P['v1'], P['v2'], tmp, SCRATCH)
        _copia(b, P['v3'], P['v2'], tmp)

        def con_datos():
            _copia(b, P['idx'], P['dpos'], tmp)
            b.sub(P['idx'], 1)
            _leer(b, dst, P['idx'], P['pad'], P.R, tmp)
            _poner(b, P['c1'], 1)
            _poner(b, P['c17'], 17)
            b.clear(P['ltflag'])
            _menor(b, P['pad'], P['c1'], P['ltflag'], P)
            b.not_(P['ltflag'], P['v1'], tmp, SCRATCH)
            b.clear(P['ltflag'])
            _menor(b, P['pad'], P['c17'], P['ltflag'], P)
            _copia(b, P['v2'], P['ltflag'], tmp)
            _copia(b, P['acc'], P['dpos'], tmp)
            b.add(P['acc'], 1)
            b.clear(P['ltflag'])
            _menor(b, P['pad'], P['acc'], P['ltflag'], P)
            _copia(b, P['v3'], P['ltflag'], tmp)
            _op_byte(b, P, 'AND16', P['v1'], P['v2'], P['xbyte'], op)
            _op_byte(b, P, 'AND16', P['xbyte'], P['v3'], P['v1'], op)
            _copia(b, oc, P['dpos'], tmp)
            _copia(b, P['acc'], P['v1'], tmp)
            b.if_(P['acc'], lambda: _resta(b, oc, P['pad'], tmp))

        # Solo si dpos > 0 (v3 == v2 == 1); b.if_ consume v3.
        b.if_(P['v3'], con_datos)
    else:
        _copia(b, oc, P['dpos'], tmp)
    return disposicion_aes(work, nk)


def emitir_aes128_cbc_pkcs7_bf(b, *, clave, clave_len=None, src, dst,
                               src_len, out_len, work, tabla=True, **kw):
    """AES-128-CBC con IV = src[0..15] y PKCS#7 (R4 /AESV2)."""
    return _emitir_aes_cbc(b, clave=clave, src=src, dst=dst, src_len=src_len,
                           out_len=out_len, work=work, nk=4, iv_en_src=True,
                           quitar_pkcs7=True, tabla=tabla)


def emitir_aes256_cbc_pkcs7_bf(b, *, clave, clave_len=None, src, dst,
                               src_len, out_len, work, tabla=True, **kw):
    """AES-256-CBC con IV = src[0..15] y PKCS#7 (R5/R6 /AESV3)."""
    return _emitir_aes_cbc(b, clave=clave, src=src, dst=dst, src_len=src_len,
                           out_len=out_len, work=work, nk=8, iv_en_src=True,
                           quitar_pkcs7=True, tabla=tabla)


def emitir_aes256_cbc_sin_relleno_bf(b, *, clave, clave_len=None, src, dst,
                                     src_len, out_len, work, tabla=True,
                                     **kw):
    """AES-256-CBC con IV cero y sin relleno (/UE y /OE de R5/R6)."""
    return _emitir_aes_cbc(b, clave=clave, src=src, dst=dst, src_len=src_len,
                           out_len=out_len, work=work, nk=8, iv_en_src=False,
                           quitar_pkcs7=False, tabla=tabla)


def emitir_aes128_cbc_bf(b, **kw):
    raise NotImplementedError(
        'AES-128-CBC sin relleno con cifrado (bucle 2.B de R6) no emitido; '
        'solo descifrado AES-128/256 CBC/PKCS#7 y /UE,/OE')


def emitir_sha256_bf(b, **kw):
    raise NotImplementedError(
        'SHA-256 en BF: pendiente (R5/R6; el descifrado AES-128/256 y '
        'R2..R4 ya están emitidos; ver PENDIENTES)')


def emitir_sha384_bf(b, **kw):
    raise NotImplementedError('SHA-384 en BF: pendiente (R6; ver '
                              'PENDIENTES)')


def emitir_sha512_bf(b, **kw):
    raise NotImplementedError('SHA-512 en BF: pendiente (R6; ver '
                              'PENDIENTES)')


PENDIENTES = [
    'Confirmar con más semillas/mensajes los emisores MD5/clave (los smokes '
    'compilados con bf2c -O0 cubren vacío, "abc", clave por objeto AESV2 y '
    'algoritmos 2/3 R2/R3; falta R4 RC4 multibloque de flujo).',
    'SHA-256/384/512 en BF (R5/R6): reutilizar el bucle de 64/80 rondas de '
    'MD5 con palabras de 32/64 bits y tablas SHA256_K; hace falta relleno '
    'big-endian y salida de 32/48/64 bytes.',
    'AES-128-CBC con cifrado por bloques (bucle 2.B de R6): el emisor BF '
    'actual solo descifra AES-128/AES-256-CBC y /UE,/OE; falta AES-128-CBC '
    'cifrado con IV encadenado y el runtime R5/R6 (hash de contraseña, '
    '/O-/U de 48 B, /OE,/UE y /Perms).',
    'Parser: el hook descifra en BF streams de contenido, Form XObject y '
    'ObjStm enteros (con longitud de salida actualizada tras AES); sigue '
    'sin descifrar cadenas de diccionarios genéricas ni admitir BFRANG, y '
    'el buffer del hook está limitado a CIFRADO_BF_CAP (60 000 B).',
    'Rendimiento/tamaño: los emisores AES-128/256 emiten ~15-20 MB de BF '
    '(tablas SBOX/INV_SBOX/MUL* y cuerpo de ronda); conviene compartir '
    'tablas con tabla=False y/o moverlas al layout del lector.',
    'Validar longitudes de buffers (clave 16 celdas para R3 XOR, msg_cap '
    'de clave_objeto, src_len del hook) frente a PDFs hostiles.',
]


__all__ = [
    'emitir_rc4_bf', 'disposicion_rc4', 'emitir_tablas_rc4_bf',
    'TAMANO_TRABAJO_RC4', 'emitir_md5_bf', 'disposicion_md5',
    'emitir_tablas_md5_bf', 'TAMANO_TRABAJO_MD5',
    'emitir_md5_iter50_bf', 'disposicion_md5_iter50',
    'TAMANO_TRABAJO_MD5_ITER50', 'emitir_clave_objeto_md5_bf',
    'emitir_clave_objeto_bf', 'disposicion_clave_objeto',
    'TAMANO_TRABAJO_CLAVE_OBJETO', 'emitir_pad_contrasena_r2_4_bf',
    'disposicion_pad', 'TAMANO_TRABAJO_PAD', 'emitir_clave_pdf_r2_4_bf',
    'emitir_clave_usuario_r2_4_bf', 'disposicion_clave_usuario',
    'emitir_clave_propietario_r2_4_bf', 'disposicion_clave_propietario',
    'emitir_calcular_u_r2_4_bf', 'emitir_calcular_u_bf',
    'emitir_verificar_u_r2_4_bf', 'disposicion_verificar_u_comp',
    'CifradoRuntimeBF', 'CIFRADO_BF_BASE', 'EMISORES_BF',
    'interfaz_rc4', 'interfaz_md5', 'interfaz_md5_iter50',
    'interfaz_clave_objeto_md5', 'interfaz_aes128_cbc_pkcs7',
    'interfaz_aes256_cbc_pkcs7', 'interfaz_aes256_cbc_sin_relleno_bf',
    'emitir_aes128_cbc_pkcs7_bf', 'emitir_aes256_cbc_pkcs7_bf',
    'emitir_aes256_cbc_sin_relleno_bf', 'emitir_aes128_cbc_bf',
    'disposicion_aes', 'TAMANO_TRABAJO_AES128', 'TAMANO_TRABAJO_AES256',
    'PENDIENTES',
    'SHA256_K', 'AES_SBOX', 'AES_INV_SBOX', 'AES_RCON',
    'AES_MUL2', 'AES_MUL3', 'AES_MUL9', 'AES_MUL11', 'AES_MUL13',
    'AES_MUL14',
]
