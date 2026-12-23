"""Descompresor zlib/DEFLATE streaming en Brainfuck puro con acceso indexado O(1).

Módulo nuevo del lector BF.  Genera un programa Brainfuck (ocho órdenes,
celdas de 64 bits, pensado para `bf2c.py` con el idioma indexado de
`indice.py`) que lee el flujo comprimido de forma secuencial (stdin con `,` o
bytes de pushback), mantiene una ventana LZ77 doble de 64 KiB (32 KiB lógicos
espejados) y entrega cada byte descomprimido a un consumidor inline, sin
buffer de salida del tamaño del stream.

API pública:
  - `emitir_flate(b, *, consumir=None, buffer=True, cap=4096,
                  verificar_adler=False, entrada_mem=None, entrada_leer=None,
                  base_fis=0) -> layout`
    Añade a `b` (un `bfasm.BF`) el programa descompresor.  `base_fis`
    desplaza las direcciones del layout a una región física propia;
    `entrada_mem` lee la entrada de una matriz indexada y `entrada_leer`
    permite un lector propio.  Devuelve un diccionario `layout` con las
    celdas de estado/resultado y la disposición de la cinta:
      layout['ESTADO']  : 0 = correcto, 1 = error de formato, 2 = buffer lleno
      layout['TOTAL']   : bytes descomprimidos emitidos (con desbordamiento
                          incluye el byte rechazado, p. ej. cap+1)
      layout['PUSH_N'], layout['PUSH_BASE'] : pila LIFO de bytes devueltos
      layout['BUF_LOW'], layout['BUF_CAP'] : buffer de salida contiguo
      layout['LIBRE_BAJO']..layout['LIBRE_ALTO'] : celdas libres (2..97) para
                          el consumidor
    Modos de consumidor:
      * `buffer=True`: escribe la salida en `BUF_LOW + TOTAL` mientras quepa
        en `cap` celdas (la salida queda contigua y en orden).  Al llenarse
        marca ESTADO=2 y detiene la descompresión.
      * `consumir`: callback `consumir(b, C)` que emite BF una sola vez dentro
        del bucle de emisión; el byte actual está en `C['BYTE']` y el índice
        en `C['TOTAL']`.  Puede escribir en celdas propias (por ejemplo, en la
        zona libre 2..97) o llamar a `emitir_leer_byte`.
  - `emitir_volcado(b, layout)`: añade a `b` el código que imprime por stdout
    `layout['TOTAL']` bytes del buffer en orden (útil en pruebas; no usar si
    hubo desbordamiento).
  - `emitir_leer_byte(b, layout, out)`: añade a `b` la lectura de un byte de la
    entrada (primero la pila de pushback, luego stdin) en la celda `out`.
  - `leer_buffer(layout, i)` / `celda_buffer(layout, i)`: dirección física del
    byte i del buffer de salida.
  - `disposicion(cap=...)`: mapa de celdas y matrices de la cinta (para
    consumidores que quieran usar las zonas reservadas).

Soporta deflate crudo y zlib (cabecera y trailer Adler-32 consumidos, sin
verificarlos por defecto), bloques almacenados, fijos y dinámicos, Huffman
canónico de dos niveles (raíz 9/6/7, subtablas de anchura variable con
capacidades clásicas 852/592/128), ventana doble espejo y copias solapadas.

Límites conocidos: la cabecera zlib con FDICT no se soporta; la verificación
Adler-32 no está implementada (se consume el trailer; `verificar_adler=True`
lanza NotImplementedError); un stream corrupto puede escribir basura en la
ventana o agotar la entrada (EOF -> 0) sin recuperación; el buffer de salida
debe caber en `cap` celdas o se marca ESTADO=2; las escrituras de tabla y
ventana en el BF compilado no limpian la cola de marcas del corredor (celdas
de scratch del dialecto indexado, nunca datos).
"""

from bfasm import BF
import indice
import tarjetas

LBASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
         35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258]
LEXTRA = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
          3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0]
DBASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
         257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193,
         12289, 16385, 24577]
DEXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
          7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13]
ORDEN_CL = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]




CLASE = [0] * 32
for _i in range(3, 12):
    CLASE[_i] = 3
for _i in range(16, 30):
    CLASE[_i] = 4
CLASE[1] = 1
CLASE[2] = 2

NOMBRES_ESCALARES = [
    'S0', 'S1', 'S2', 'S3', 'S4', 'S5', 'S6',
    'BR_POS', 'BR_END', 'BR_AVAIL', 'BR_BOFF', 'BR_LIM', 'BR_CONT',
    'BR_FLAG', 'BR_FLAG2', 'PUSH_N', 'BYTE_IN', 'TMPB',
    'FL_ESTADO', 'FL_TOTAL', 'ACTIVO', 'FASE', 'FASE_SIG', 'FDISP',
    'BFINAL', 'BTYPE', 'MODO_ZLIB', 'MODO_EMIT', 'EMIT_CONT',
    'LEN', 'DIST', 'SRC', 'BYTE', 'W', 'W2',
    'SYM', 'OP', 'VAL', 'BITS', 'CL', 'CL2', 'DOP', 'DVAL', 'DBITS', 'DCL',
    'IDX9', 'IDX6', 'EXTRA', 'BASEC', 'KVAR', 'IDX', 'WEIGHT', 'COUNT',
    'BITV', 'Q', 'REV', 'CODE', 'TMPC', 'HLIT', 'HDIST', 'HCLEN', 'PREV',
    'TOTAL_LENS', 'NSYMS', 'LENS_I', 'REP', 'STEP', 'SUB_IDX', 'TAB_USED',
    'SUB_OFF', 'SUB_W', 'PREFIX', 'HIGH', 'LOW', 'LENACT',
    'BUF_IDX', 'BUF_REST', 'BCONST', 'BCONST2', 'TMPN', 'CMPFLAG',
    'LOOPC', 'LOOPK', 'LOOPR', 'LOOPL', 'LOOPS', 'LOOPA', 'LOOPB',
    'N0', 'N1', 'N2', 'N3', 'MODE_F', 'RES', 'TMPLD', 'TMPDI', 'SHIFT',
    'C_REG', 'C_SYM', 'C_OP', 'C_VAL', 'C_BITS', 'C_LEN', 'C_DIST',
    'C_IDX', 'C_IDX2', 'AUX1', 'AUX2', 'AUX3', 'AUX4', 'LENS_OFF',
    'PUSH_F1', 'PUSH_F2', 'RAW_FLAG', 'CONS_FLAG', 'BRANCH_F', 'CL_ORIG',
    'TIPO_TABLA', 'FL_LEIDOS', 'FL_MAXIN',
]


def disposicion(cap=4096, base_fis=0):
    """Calcula direcciones de la cinta para un modo de consumidor."""
    max_idx = max(65535, 32767, cap - 1 if cap else 0)
    A = max_idx + 100
    C = {}
    ocupado = A + 4
    for nombre in NOMBRES_ESCALARES:
        C[nombre] = ocupado
        ocupado += 1
    B = {}
    LOW = {}
    SIZE = {}
    orden = []

    def arr(nombre, tam):
        nonlocal ocupado
        LOW[nombre] = ocupado
        B[nombre] = ocupado + tam - 1
        SIZE[nombre] = tam
        C['B_' + nombre] = B[nombre]
        C['L_' + nombre] = LOW[nombre]
        C['N_' + nombre] = tam
        ocupado += tam
        orden.append(nombre)

    arr('PUSH', 8)
    arr('PESOS', 16)
    arr('ORDEN', 19)
    arr('MOD8', 32)
    arr('CLASE', 32)
    arr('LT', 272)
    arr('BIT8', 2048)
    arr('BR_BITS', 256)
    arr('LOP', 288)
    arr('LVAL', 288)
    arr('DOP', 32)
    arr('DVAL', 32)
    arr('CNT', 16)
    arr('NEXT', 16)
    arr('SUBW', 512)
    arr('SUBOFF', 512)
    arr('LENS', 320)
    arr('PRE_OP', 128)
    arr('PRE_VAL', 128)
    arr('PRE_BITS', 128)
    arr('LL_OP', 852)
    arr('LL_VAL', 852)
    arr('LL_BITS', 852)
    arr('D_OP', 592)
    arr('D_VAL', 592)
    arr('D_BITS', 592)
    if cap:
        arr('BUF', cap)
    arr('WIN', 65536)
    C['TABLA_TOTAL'] = ocupado
    C['A'] = A
    C['B'] = B
    C['L'] = LOW
    C['N'] = SIZE
    C['COR_TMP'] = A + 1
    C['BUF_CAP'] = cap
    if base_fis:
        es_dir = set(NOMBRES_ESCALARES) | {'A', 'COR_TMP'}
        for k, v in list(C.items()):
            if k in es_dir:
                C[k] = v + base_fis
            elif k.startswith('B_') or k.startswith('L_'):
                C[k] = v + base_fis
            elif k == 'B' or k == 'L':
                C[k] = {kk: vv + base_fis for kk, vv in v.items()}
    return C


def _poner(b, addr, val, tmp):
    """addr = val; tmp (cerca de addr) debe valer 0."""
    assert 0 <= val <= 0xFFFFFFFFFFFFFFFF
    b.clear(addr)
    if val <= 20:
        if val:
            b.add(addr, val)
        return
    b.clear(tmp)
    digs = str(val)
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


def _copia(b, src, dst, tmp):
    """dst += src; conserva src; tmp (a cero) queda a cero."""
    assert src != dst and tmp != src and tmp != dst
    b.clear(tmp)
    b.copy(src, dst, tmp)


def _sumar(b, dst, src):
    """dst += src; conserva src. Usa S3."""
    S3 = C_global['S3']
    b.clear(S3)
    b.copy(src, dst, S3)


def _restar(b, dst, src):
    """dst -= src; conserva src. Usa S0 y S3."""
    S0, S3 = C_global['S0'], C_global['S3']
    b.clear(S0)
    b.clear(S3)
    b.copy(src, S0, S3)
    b.while_(S0, lambda: (b.sub(dst, 1), b.sub(S0, 1)))
    b.clear(S3)


def _doble(b, addr):
    """addr *= 2. Usa S0 y S3."""
    S0, S3 = C_global['S0'], C_global['S3']
    b.clear(S0)
    b.clear(S3)
    b.copy(addr, S0, S3)
    b.clear(addr)
    b.while_(S0, lambda: (b.sub(S0, 1), b.add(addr, 2)))
    b.clear(S3)


def _mitad(b, C, celda, q, bitv):
    """celda -> q = celda//2; bitv = celda%2. Destruye celda."""
    S0 = C['S0']
    b.clear(q)
    b.clear(bitv)
    def vuelta():
        b.sub(celda, 1)

        S1 = C['S1']
        b.clear(S1)
        b.add(S1, 1)
        _restar(b, S1, bitv)
        b.clear(bitv)
        _sumar(b, bitv, S1)

        _si_cero(b, bitv, lambda: b.add(q, 1))
    b.while_(celda, vuelta)


def _mul_const(b, dst, src, k):
    """dst = src * k; conserva src. Usa S0 y S3."""
    S0, S3 = C_global['S0'], C_global['S3']
    b.clear(dst)
    b.clear(S0)
    b.clear(S3)
    b.copy(src, S0, S3)
    b.while_(S0, lambda: (b.sub(S0, 1), b.add(dst, k)))
    b.clear(S3)


def _es_cero(b, a, out):
    """out = (a == 0). Conserva a. Usa S0 y S3."""
    S0, S3 = C_global['S0'], C_global['S3']
    b.clear(S0)
    b.clear(S3)
    b.copy(a, S0, S3)
    b.clear(out)
    b.add(out, 1)
    b.if_(S0, lambda: b.clear(out))
    b.clear(S3)


def _si(b, cond, body):
    """if cond != 0: body(). Conserva cond. Usa S4 y S3."""
    S4, S3 = C_global['S4'], C_global['S3']
    b.clear(S4)
    b.clear(S3)
    b.copy(cond, S4, S3)
    b.if_(S4, body)


def _si_cero(b, cond, body):
    """if cond == 0: body(). Conserva cond."""
    _es_cero(b, cond, C_global['S4'])
    b.if_(C_global['S4'], body)

def _si_no_cero(b, cond, body):
    """if cond != 0: body(). Conserva cond."""
    _si(b, cond, body)


def _igual(b, a, val, out):
    """out = (a == val). Conserva a. Usa S0 y S3."""
    S0, S3 = C_global['S0'], C_global['S3']
    b.clear(S0)
    b.clear(S3)
    b.copy(a, S0, S3)
    b.sub(S0, val)
    b.clear(out)
    b.add(out, 1)
    b.if_(S0, lambda: b.clear(out))
    b.clear(S3)


def _si_igual(b, a, val, body):
    _igual(b, a, val, C_global['S4'])
    b.if_(C_global['S4'], body)


def _si_no_igual(b, a, val, body):
    _igual(b, a, val, C_global['S4'])
    _si_cero(b, C_global['S4'], body)


def _igual_celda(b, a, c, out):
    """out = (a == c). Conserva a y c."""
    S0, S2, S3 = C_global['S0'], C_global['S2'], C_global['S3']
    b.clear(S0)
    b.clear(S2)
    b.clear(S3)
    b.copy(a, S0, S3)
    b.copy(c, S2, S3)
    b.while_(S2, lambda: (b.sub(S0, 1), b.sub(S2, 1)))
    b.clear(out)
    b.add(out, 1)
    b.if_(S0, lambda: b.clear(out))
    b.clear(S3)


def _si_igual_celda(b, a, c, body):
    _igual_celda(b, a, c, C_global['S4'])
    b.if_(C_global['S4'], body)


def _lt(b, a, c, out):
    """out = (a < c). Conserva a y c; usa S0..S3."""
    C = C_global
    b.lt(a, c, out, C['S0'], C['S1'], C['S3'], scratch=C['S2'])


def _si_lt(b, a, c, body):
    _lt(b, a, c, C_global['S4'])
    b.if_(C_global['S4'], body)


def _si_no_lt(b, a, c, body):
    _lt(b, a, c, C_global['S4'])
    _si_cero(b, C_global['S4'], body)


def _lerr(b, C, arr, idx, out):
    indice.leer_idx(b, corredor=C['A'], base=C['B_' + arr], idx=idx,
                    out=out, tmp=C['COR_TMP'])


def _eerr(b, C, arr, idx, val):
    indice.escribir_idx(b, corredor=C['A'], base=C['B_' + arr], idx=idx,
                        val=val, tmp=C['COR_TMP'])


def _init_secuencial(b, pares):
    """Inicializa celdas contiguas crecientes con valores constantes.

    Emite BF directo; usa la celda siguiente como temporal decimal.  Deja el
    puntero en la última celda inicializada.
    """
    assert pares
    pares = sorted(pares)
    direccion = pares[0][0]
    partes = []
    anterior = None
    for i, (addr, val) in enumerate(pares):
        if anterior is not None:
            if addr > anterior:
                partes.append('>' * (addr - anterior))
            elif addr < anterior:
                partes.append('<' * (anterior - addr))
        anterior = addr
        partes.append('[-]')
        if val <= 20:
            partes.append('+' * val)
        else:
            digs = str(val)
            partes.append('+' * int(digs[0]))
            for ch in digs[1:]:
                d = int(ch)
                partes.append('>[-]<')
                partes.append('[->++++++++++<]')
                partes.append('>[-<+>]<')
                if d:
                    partes.append('+' * d)
    b.at(direccion)
    b.raw(''.join(partes))


C_global = {}


def _preparar_layout(cap, base_fis=0):
    C = disposicion(cap, base_fis)
    C_global.clear()
    C_global.update(C)
    return C


def _inicializar_estaticas(b, C):
    B, L = C['B'], C['L']
    pares = []

    def add_arr(nombre, vals):
        tam = C['N_' + nombre]
        assert len(vals) == tam, (nombre, len(vals), tam)
        for i, v in enumerate(vals):
            pares.append((B[nombre] - i, v))

    add_arr('PESOS', [1 << i for i in range(16)])
    add_arr('ORDEN', ORDEN_CL)
    add_arr('MOD8', [i % 8 for i in range(32)])
    add_arr('CLASE', CLASE)
    lt = [0] * 272
    for a in range(16):
        for n in range(16):
            lt[a * 16 + n] = 1 if a < n else 0
    add_arr('LT', lt)
    lop = [0] * 288
    lval = [0] * 288
    for s in range(256):
        lop[s] = 1
        lval[s] = s
    lop[256] = 2
    for k in range(29):
        lop[257 + k] = 16 + LEXTRA[k]
        lval[257 + k] = LBASE[k]
    add_arr('LOP', lop)
    add_arr('LVAL', lval)
    dop = [0] * 32
    dval = [0] * 32
    for s in range(30):
        dop[s] = 16 + DEXTRA[s]
        dval[s] = DBASE[s]
    add_arr('DOP', dop)
    add_arr('DVAL', dval)
    bit8 = [0] * 2048
    for by in range(256):
        for k in range(8):
            bit8[by * 8 + k] = (by >> k) & 1
    add_arr('BIT8', bit8)
    pares.sort()
    _init_secuencial(b, pares)


def _limpiar_contiguo(b, low, tam):
    """Pone a cero tam celdas contiguas con BF directo."""
    b.at(low)
    b.raw('[-]' + '>[-]' * (tam - 1))






def _entrada_byte(b, C, out):
    """Lee un byte de la pila de pushback o de la fuente de entrada en out."""

    b.clear(C['PUSH_F1'])
    b.clear(C['S3'])
    b.copy(C['PUSH_N'], C['PUSH_F1'], C['S3'])
    def pop():
        b.sub(C['PUSH_N'], 1)
        b.clear(C['TMPB'])
        b.clear(C['S3'])
        b.copy(C['PUSH_N'], C['TMPB'], C['S3'])
        _lerr(b, C, 'PUSH', C['TMPB'], out)

    def agota():
        _poner(b, C['FL_ESTADO'], 1, C['S6'])
        b.clear(C['ACTIVO'])
        b.clear(C['EMIT_CONT'])
        b.clear(out)

    def stdin():
        # Tope de entrada: un flujo corrupto o sin BFINAL no consume la
        # fuente sin fin; al agotar el cupo se marca error y se para el bucle.
        _lt(b, C['FL_LEIDOS'], C['FL_MAXIN'], C['CMPFLAG'])
        def lee():
            b.add(C['FL_LEIDOS'], 1)
            mem = C.get('MEM')
            leer = C.get('ENTRADA')
            if leer is not None:
                leer(b, C, out)
            elif mem is not None:
                indice.leer_idx(b, corredor=mem['corredor'],
                                base=mem['base'], idx=mem['idx'],
                                out=out, tmp=mem['tmp'])
                b.add(mem['idx'], 1)
            else:
                b.at(out)
                b.emit(',')
        _si_no_cero(b, C['CMPFLAG'], lee)
        _si_cero(b, C['CMPFLAG'], agota)

    _si_no_cero(b, C['PUSH_F1'], pop)
    _si_cero(b, C['PUSH_F1'], stdin)


def _cargar_byte_bits(b, C):
    """Carga un byte de entrada en la cola BR_BITS y actualiza contadores."""
    _entrada_byte(b, C, C['BYTE_IN'])
    _mul_const(b, C['IDX'], C['BYTE_IN'], 8)
    _poner(b, C['LOOPK'], 8, C['S6'])
    def cuerpo():
        _lerr(b, C, 'BIT8', C['IDX'], C['BITV'])
        _eerr(b, C, 'BR_BITS', C['BR_END'], C['BITV'])
        b.add(C['IDX'], 1)
        b.add(C['BR_END'], 1)
        b.sub(C['LOOPK'], 1)
    b.while_(C['LOOPK'], cuerpo)
    b.add(C['BR_AVAIL'], 8)
    b.sub(C['BR_LIM'], 8)


def _compactar_bits(b, C):
    """Mueve los BR_AVAIL bits válidos al principio de BR_BITS."""
    b.clear(C['LOOPK'])
    _copia(b, C['BR_AVAIL'], C['LOOPK'], C['S3'])
    def cuerpo():

        b.clear(C['IDX'])
        _sumar(b, C['IDX'], C['BR_POS'])
        _sumar(b, C['IDX'], C['LOOPK'])
        _lerr(b, C, 'BR_BITS', C['IDX'], C['BITV'])
        _eerr(b, C, 'BR_BITS', C['LOOPK'], C['BITV'])
        b.sub(C['LOOPK'], 1)

    b.clear(C['LOOPC'])
    _copia(b, C['BR_AVAIL'], C['LOOPC'], C['S3'])

    b.clear(C['LOOPK'])
    def cuerpo2():
        b.clear(C['IDX'])
        _sumar(b, C['IDX'], C['BR_POS'])
        _sumar(b, C['IDX'], C['LOOPK'])
        _lerr(b, C, 'BR_BITS', C['IDX'], C['BITV'])
        _eerr(b, C, 'BR_BITS', C['LOOPK'], C['BITV'])
        b.add(C['LOOPK'], 1)
        b.sub(C['LOOPC'], 1)
    b.while_(C['LOOPC'], cuerpo2)
    b.clear(C['BR_END'])
    _sumar(b, C['BR_END'], C['BR_AVAIL'])
    b.clear(C['BR_POS'])

    _poner(b, C['BR_LIM'], 256, C['S6'])
    _restar(b, C['BR_LIM'], C['BR_END'])


def _br_asegurar_const(b, C, n):
    """Garantiza al menos n bits en la cola (n constante 1..13)."""
    _poner(b, C['BR_CONT'], 1, C['S6'])
    def vuelta():

        _mul_const(b, C['IDX'], C['BR_AVAIL'], 16)
        b.add(C['IDX'], n)
        _lerr(b, C, 'LT', C['IDX'], C['BR_FLAG'])
        _es_cero(b, C['BR_FLAG'], C['BR_FLAG2'])
        def carga():

            _poner(b, C['BCONST'], 8, C['S6'])
            _lt(b, C['BR_LIM'], C['BCONST'], C['CMPFLAG'])
            _si_no_cero(b, C['CMPFLAG'], lambda: _compactar_bits(b, C))
            _cargar_byte_bits(b, C)
        _si_no_cero(b, C['BR_FLAG'], carga)
        _si_no_cero(b, C['BR_FLAG2'], lambda: b.clear(C['BR_CONT']))
    b.while_(C['BR_CONT'], vuelta)


def _br_asegurar_var(b, C, ncell):
    """Garantiza al menos ncell bits en la cola."""
    _poner(b, C['BR_CONT'], 1, C['S6'])
    def vuelta():
        _lt(b, C['BR_AVAIL'], ncell, C['BR_FLAG'])
        _es_cero(b, C['BR_FLAG'], C['BR_FLAG2'])
        def carga():
            _poner(b, C['BCONST'], 8, C['S6'])
            _lt(b, C['BR_LIM'], C['BCONST'], C['CMPFLAG'])
            _si_no_cero(b, C['CMPFLAG'], lambda: _compactar_bits(b, C))
            _cargar_byte_bits(b, C)
        _si_no_cero(b, C['BR_FLAG'], carga)
        _si_no_cero(b, C['BR_FLAG2'], lambda: b.clear(C['BR_CONT']))
    b.while_(C['BR_CONT'], vuelta)


def _br_peek_const(b, C, n, out):
    """out = siguientes n bits (sin consumir); n constante."""
    _br_asegurar_const(b, C, n)
    b.clear(out)
    b.clear(C['WEIGHT'])
    b.add(C['WEIGHT'], 1)
    _poner(b, C['COUNT'], n, C['S6'])
    b.clear(C['LOOPK'])
    def vuelta():
        b.clear(C['IDX'])
        _sumar(b, C['IDX'], C['BR_POS'])
        _sumar(b, C['IDX'], C['LOOPK'])
        _lerr(b, C, 'BR_BITS', C['IDX'], C['BITV'])
        _si_no_cero(b, C['BITV'], lambda: _sumar(b, out, C['WEIGHT']))
        _doble(b, C['WEIGHT'])
        b.add(C['LOOPK'], 1)
        b.sub(C['COUNT'], 1)
    b.while_(C['COUNT'], vuelta)


def _sumar_const(b, dst, w):
    """dst += w (constante <= 256)."""
    b.add(dst, w)


def _br_peek_var(b, C, ncell, out):
    """out = siguientes ncell bits (sin consumir)."""
    _br_asegurar_var(b, C, ncell)
    b.clear(out)
    b.clear(C['LOOPK'])
    b.clear(C['WEIGHT'])
    b.add(C['WEIGHT'], 1)
    b.clear(C['COUNT'])
    _copia(b, ncell, C['COUNT'], C['S3'])
    def vuelta():
        b.clear(C['IDX'])
        _sumar(b, C['IDX'], C['BR_POS'])
        _sumar(b, C['IDX'], C['LOOPK'])
        _lerr(b, C, 'BR_BITS', C['IDX'], C['BITV'])
        _si_no_cero(b, C['BITV'], lambda: _sumar(b, out, C['WEIGHT']))
        _doble(b, C['WEIGHT'])
        b.add(C['LOOPK'], 1)
        b.sub(C['COUNT'], 1)
    b.while_(C['COUNT'], vuelta)


def _br_consumir_const(b, C, n):
    b.add(C['BR_POS'], n)
    b.sub(C['BR_AVAIL'], n)
    b.clear(C['IDX'])
    _sumar(b, C['IDX'], C['BR_BOFF'])
    if n:
        b.add(C['IDX'], n)
    _lerr(b, C, 'MOD8', C['IDX'], C['BR_BOFF'])


def _br_consumir_var(b, C, ncell):
    _sumar(b, C['BR_POS'], ncell)
    _restar(b, C['BR_AVAIL'], ncell)
    b.clear(C['IDX'])
    _sumar(b, C['IDX'], C['BR_BOFF'])
    _sumar(b, C['IDX'], ncell)
    _lerr(b, C, 'MOD8', C['IDX'], C['BR_BOFF'])


def _br_get_const(b, C, n, out):
    _br_peek_const(b, C, n, out)
    _br_consumir_const(b, C, n)


def _br_get_var(b, C, ncell, out):
    _br_peek_var(b, C, ncell, out)
    _br_consumir_var(b, C, ncell)


def _br_alinear(b, C):
    """Descarta los bits que faltan del byte actual."""
    def cuerpo():
        b.clear(C['TMPN'])
        _poner(b, C['TMPN'], 8, C['S6'])
        _restar(b, C['TMPN'], C['BR_BOFF'])
        _br_consumir_var(b, C, C['TMPN'])
    _si_no_cero(b, C['BR_BOFF'], cuerpo)


def _drenar_byte_cola(b, C, out):
    """Extrae 8 bits de la cola (debe haber al menos 8) y los consume."""
    b.clear(out)
    b.clear(C['WEIGHT'])
    b.add(C['WEIGHT'], 1)
    _poner(b, C['COUNT'], 8, C['S6'])
    b.clear(C['LOOPK'])
    def bit8():
        b.clear(C['IDX'])
        _sumar(b, C['IDX'], C['BR_POS'])
        _sumar(b, C['IDX'], C['LOOPK'])
        _lerr(b, C, 'BR_BITS', C['IDX'], C['BITV'])
        _si_no_cero(b, C['BITV'], lambda: _sumar(b, out, C['WEIGHT']))
        _doble(b, C['WEIGHT'])
        b.add(C['LOOPK'], 1)
        b.sub(C['COUNT'], 1)
    b.while_(C['COUNT'], bit8)
    _poner(b, C['BCONST'], 8, C['S6'])
    _br_consumir_const(b, C, 8)


def _raw_byte(b, C, out):
    """Lee un byte crudo alineado: drena la cola o lee de entrada."""
    b.clear(C['RAW_FLAG'])
    _poner(b, C['BCONST'], 8, C['S6'])
    _lt(b, C['BR_AVAIL'], C['BCONST'], C['RAW_FLAG'])
    def drena():
        _drenar_byte_cola(b, C, out)
    def directo():
        _entrada_byte(b, C, out)
    _si_no_cero(b, C['RAW_FLAG'], directo)
    _si_cero(b, C['RAW_FLAG'], drena)


def _push_byte(b, C, val):
    """Apila val en PUSH (LIFO)."""
    b.clear(C['IDX'])
    _copia(b, C['PUSH_N'], C['IDX'], C['S3'])
    _eerr(b, C, 'PUSH', C['IDX'], val)
    b.add(C['PUSH_N'], 1)






def _construir_tabla(b, C, tipo, nsyms, rootbits, maxbits, cap, lens_off=None, nsyms_cell=None):
    """Construye la tabla activa del tipo dado desde LENS[lens_off + i]."""
    B, L = C['B'], C['L']
    def lee_lens(idx_cell, out):
        if lens_off is None:
            _lerr(b, C, 'LENS', idx_cell, out)
        else:
            b.clear(C['TMPLD'])
            _sumar(b, C['TMPLD'], idx_cell)
            _sumar(b, C['TMPLD'], lens_off)
            _lerr(b, C, 'LENS', C['TMPLD'], out)
    if nsyms_cell is None:
        _poner(b, C['NSYMS'], nsyms, C['S6'])
    elif nsyms_cell != C['NSYMS']:
        b.clear(C['NSYMS'])
        _sumar(b, C['NSYMS'], nsyms_cell)

    for arr in ('CNT', 'NEXT'):
        _limpiar_contiguo(b, L[arr], C['N_' + arr])
    if maxbits > rootbits:
        nroot = 1 << rootbits
        _limpiar_contiguo(b, B['SUBW'] - nroot + 1, nroot)
        _limpiar_contiguo(b, B['SUBOFF'] - nroot + 1, nroot)
    _limpiar_contiguo(b, L[tipo + '_OP'], cap)

    _poner(b, C['LENS_I'], 0, C['S6'])
    b.clear(C['LOOPR'])
    _sumar(b, C['LOOPR'], C['NSYMS'])

    def cuenta():
        lee_lens(C['LENS_I'], C['RES'])
        def suma_l():
            _lerr(b, C, 'CNT', C['RES'], C['TMPN'])
            b.add(C['TMPN'], 1)
            _eerr(b, C, 'CNT', C['RES'], C['TMPN'])
        _si_no_cero(b, C['RES'], suma_l)
        b.add(C['LENS_I'], 1)
        b.sub(C['LOOPR'], 1)
    b.while_(C['LOOPR'], cuenta)

    def celda(arr, i):
        return B[arr] - i
    b.clear(celda('NEXT', 0))
    b.clear(C['CODE'])
    for l in range(1, maxbits + 1):
        _sumar(b, C['CODE'], celda('CNT', l - 1))
        _doble(b, C['CODE'])
        b.clear(celda('NEXT', l))
        _copia(b, C['CODE'], celda('NEXT', l), C['S3'])

    def calcular_rev(longitud_cell):
        """REV = invertir los longitud_cell bits bajos de CODE (usa TMPC)."""
        b.clear(C['TMPC'])
        _copia(b, C['CODE'], C['TMPC'], C['S3'])
        b.clear(C['REV'])
        b.clear(C['LOOPK'])
        _copia(b, longitud_cell, C['LOOPK'], C['S3'])
        def paso_rev():
            _mitad(b, C, C['TMPC'], C['Q'], C['BITV'])
            b.clear(C['TMPC'])
            _copia(b, C['Q'], C['TMPC'], C['S3'])
            _doble(b, C['REV'])
            _sumar(b, C['REV'], C['BITV'])
            b.sub(C['LOOPK'], 1)
        b.while_(C['LOOPK'], paso_rev)

    def prefijo_desde_rev():
        """HIGH = REV >> rootbits; PREFIX = REV - HIGH*2^rootbits."""
        b.clear(C['HIGH'])
        _copia(b, C['REV'], C['HIGH'], C['S3'])
        _poner(b, C['LOOPK'], rootbits, C['S6'])
        def paso_shift():
            _mitad(b, C, C['HIGH'], C['Q'], C['BITV'])
            b.clear(C['HIGH'])
            _copia(b, C['Q'], C['HIGH'], C['S3'])
            b.sub(C['LOOPK'], 1)
        b.while_(C['LOOPK'], paso_shift)
        _mul_const(b, C['LOW'], C['HIGH'], 1 << rootbits)
        b.clear(C['PREFIX'])
        _sumar(b, C['PREFIX'], C['REV'])
        _restar(b, C['PREFIX'], C['LOW'])

    def bucle_simbolos_por_longitud(procesar):
        """Recorre l=1..maxbits y s=0..nsyms-1; llama procesar(L, simbolo)."""
        _poner(b, C['LOOPL'], 1, C['S6'])
        _poner(b, C['LOOPA'], maxbits, C['S6'])
        def por_l():

            _lerr(b, C, 'NEXT', C['LOOPL'], C['CODE'])
            _poner(b, C['LENS_I'], 0, C['S6'])
            b.clear(C['LOOPB'])
            _sumar(b, C['LOOPB'], C['NSYMS'])
            def por_s():
                lee_lens(C['LENS_I'], C['RES'])
                def coincide():
                    procesar(C['LOOPL'], C['LENS_I'])
                    b.add(C['CODE'], 1)
                _si_igual_celda(b, C['RES'], C['LOOPL'], coincide)
                b.add(C['LENS_I'], 1)
                b.sub(C['LOOPB'], 1)
            b.while_(C['LOOPB'], por_s)
            b.add(C['LOOPL'], 1)
            b.sub(C['LOOPA'], 1)
        b.while_(C['LOOPA'], por_l)

    _poner(b, C['BCONST'], rootbits, C['S6'])
    _poner(b, C['BCONST2'], rootbits + 1, C['S6'])
    if maxbits > rootbits:
        def pass1(Lc, Sc):
            def largo():
                calcular_rev(Lc)
                prefijo_desde_rev()

                b.clear(C['EXTRA'])
                _sumar(b, C['EXTRA'], Lc)
                _restar(b, C['EXTRA'], C['BCONST'])

                _lerr(b, C, 'SUBW', C['PREFIX'], C['SUB_W'])
                _lt(b, C['SUB_W'], C['EXTRA'], C['CMPFLAG'])
                def actualiza():
                    _eerr(b, C, 'SUBW', C['PREFIX'], C['EXTRA'])
                _si_no_cero(b, C['CMPFLAG'], actualiza)
            _si_lt(b, C['BCONST'], Lc, largo)
        bucle_simbolos_por_longitud(pass1)


    _poner(b, C['TAB_USED'], 1 << rootbits, C['S6'])
    if maxbits > rootbits:
        _poner(b, C['LOOPL'], 0, C['S6'])
        _poner(b, C['LOOPA'], 1 << rootbits, C['S6'])
        def asigna_prefijos():
            _lerr(b, C, 'SUBW', C['LOOPL'], C['SUB_W'])
            def hay():
                b.clear(C['SUB_OFF'])
                _copia(b, C['TAB_USED'], C['SUB_OFF'], C['S3'])
                _eerr(b, C, 'SUBOFF', C['LOOPL'], C['SUB_OFF'])

                b.clear(C['TMPN'])
                _sumar(b, C['TMPN'], C['SUB_W'])
                b.add(C['TMPN'], 2)
                _eerr(b, C, tipo + '_OP', C['LOOPL'], C['TMPN'])
                _eerr(b, C, tipo + '_VAL', C['LOOPL'], C['SUB_OFF'])
                b.clear(C['TMPN'])
                _eerr(b, C, tipo + '_BITS', C['LOOPL'], C['TMPN'])

                b.clear(C['TMPN'])
                _lerr(b, C, 'PESOS', C['SUB_W'], C['TMPN'])
                _sumar(b, C['TAB_USED'], C['TMPN'])
            _si_no_cero(b, C['SUB_W'], hay)
            b.add(C['LOOPL'], 1)
            b.sub(C['LOOPA'], 1)
        b.while_(C['LOOPA'], asigna_prefijos)

    def escribe_entrada(indice_cell, op_cell, val_cell, bits_cell):
        _eerr(b, C, tipo + '_OP', indice_cell, op_cell)
        _eerr(b, C, tipo + '_VAL', indice_cell, val_cell)
        _eerr(b, C, tipo + '_BITS', indice_cell, bits_cell)

    def fill_simbolo(Lc, Sc):

        if tipo == 'PRE':
            _poner(b, C['C_OP'], 1, C['S6'])
            b.clear(C['C_VAL'])
            _copia(b, Sc, C['C_VAL'], C['S3'])
        else:
            _lerr(b, C, tipo[0] + 'OP', Sc, C['C_OP'])
            _lerr(b, C, tipo[0] + 'VAL', Sc, C['C_VAL'])
        calcular_rev(Lc)
        def corto():
            b.clear(C['C_BITS'])
            _copia(b, Lc, C['C_BITS'], C['S3'])

            _lerr(b, C, 'PESOS', Lc, C['STEP'])

            b.clear(C['EXTRA'])
            _sumar(b, C['EXTRA'], C['BCONST'])
            _restar(b, C['EXTRA'], Lc)
            _lerr(b, C, 'PESOS', C['EXTRA'], C['REP'])
            b.clear(C['SUB_IDX'])
            _copia(b, C['REV'], C['SUB_IDX'], C['S3'])
            def repite():
                escribe_entrada(C['SUB_IDX'], C['C_OP'], C['C_VAL'], C['C_BITS'])
                _sumar(b, C['SUB_IDX'], C['STEP'])
                b.sub(C['REP'], 1)
            b.while_(C['REP'], repite)
        _si_lt(b, Lc, C['BCONST2'], corto)
        if maxbits > rootbits:
            def largo():
                prefijo_desde_rev()
                _lerr(b, C, 'SUBOFF', C['PREFIX'], C['SUB_OFF'])
                _lerr(b, C, 'SUBW', C['PREFIX'], C['SUB_W'])

                b.clear(C['EXTRA'])
                _sumar(b, C['EXTRA'], Lc)
                _restar(b, C['EXTRA'], C['BCONST'])

                b.clear(C['C_BITS'])
                _copia(b, C['EXTRA'], C['C_BITS'], C['S3'])

                _lerr(b, C, 'PESOS', C['EXTRA'], C['STEP'])

                b.clear(C['TMPN'])
                _sumar(b, C['TMPN'], C['SUB_W'])
                _restar(b, C['TMPN'], C['EXTRA'])
                _lerr(b, C, 'PESOS', C['TMPN'], C['REP'])

                b.clear(C['SUB_IDX'])
                _sumar(b, C['SUB_IDX'], C['SUB_OFF'])
                _sumar(b, C['SUB_IDX'], C['HIGH'])
                def repite2():
                    escribe_entrada(C['SUB_IDX'], C['C_OP'], C['C_VAL'], C['C_BITS'])
                    _sumar(b, C['SUB_IDX'], C['STEP'])
                    b.sub(C['REP'], 1)
                b.while_(C['REP'], repite2)
            _si_lt(b, C['BCONST'], Lc, largo)
    def pass2(Lc, Sc):
        fill_simbolo(Lc, Sc)
    bucle_simbolos_por_longitud(pass2)






def _decodificar_ll(b, C):
    """Decodifica un símbolo litlen: deja OP, VAL, CL."""
    _br_peek_const(b, C, 9, C['IDX9'])
    _lerr(b, C, 'LL_OP', C['IDX9'], C['OP'])
    _lerr(b, C, 'CLASE', C['OP'], C['CL'])
    def ptr():

        _br_consumir_const(b, C, 9)

        b.clear(C['BITS'])
        _sumar(b, C['BITS'], C['OP'])
        b.sub(C['BITS'], 2)
        _lerr(b, C, 'LL_VAL', C['IDX9'], C['BASEC'])
        _br_peek_var(b, C, C['BITS'], C['KVAR'])
        b.clear(C['SUB_IDX'])
        _sumar(b, C['SUB_IDX'], C['BASEC'])
        _sumar(b, C['SUB_IDX'], C['KVAR'])
        _lerr(b, C, 'LL_OP', C['SUB_IDX'], C['OP'])
        _lerr(b, C, 'LL_VAL', C['SUB_IDX'], C['VAL'])
        _lerr(b, C, 'LL_BITS', C['SUB_IDX'], C['BITS'])
        _lerr(b, C, 'CLASE', C['OP'], C['CL'])
        _br_consumir_var(b, C, C['BITS'])
    def directo():
        _lerr(b, C, 'LL_VAL', C['IDX9'], C['VAL'])
        _lerr(b, C, 'LL_BITS', C['IDX9'], C['BITS'])
        _br_consumir_var(b, C, C['BITS'])
    b.clear(C['BRANCH_F'])
    _igual(b, C['CL'], 3, C['BRANCH_F'])
    _si_no_cero(b, C['BRANCH_F'], ptr)
    _si_cero(b, C['BRANCH_F'], directo)


def _decodificar_dist(b, C):
    """Decodifica un símbolo de distancia: deja DOP, DVAL, DCL en CL."""
    _br_peek_const(b, C, 6, C['IDX6'])
    _lerr(b, C, 'D_OP', C['IDX6'], C['DOP'])
    _lerr(b, C, 'CLASE', C['DOP'], C['CL'])
    def ptr():
        _br_consumir_const(b, C, 6)
        b.clear(C['DBITS'])
        _sumar(b, C['DBITS'], C['DOP'])
        b.sub(C['DBITS'], 2)
        _lerr(b, C, 'D_VAL', C['IDX6'], C['BASEC'])
        _br_peek_var(b, C, C['DBITS'], C['KVAR'])
        b.clear(C['SUB_IDX'])
        _sumar(b, C['SUB_IDX'], C['BASEC'])
        _sumar(b, C['SUB_IDX'], C['KVAR'])
        _lerr(b, C, 'D_OP', C['SUB_IDX'], C['DOP'])
        _lerr(b, C, 'D_VAL', C['SUB_IDX'], C['DVAL'])
        _lerr(b, C, 'D_BITS', C['SUB_IDX'], C['DBITS'])
        _lerr(b, C, 'CLASE', C['DOP'], C['CL'])
        _br_consumir_var(b, C, C['DBITS'])
    def directo():
        _lerr(b, C, 'D_VAL', C['IDX6'], C['DVAL'])
        _lerr(b, C, 'D_BITS', C['IDX6'], C['DBITS'])
        _br_consumir_var(b, C, C['DBITS'])
    b.clear(C['BRANCH_F'])
    _igual(b, C['CL'], 3, C['BRANCH_F'])
    _si_no_cero(b, C['BRANCH_F'], ptr)
    _si_cero(b, C['BRANCH_F'], directo)


def _decodificar_pre(b, C):
    """Decodifica un símbolo del precode (raiz 7 sin subtablas): VAL."""
    _br_peek_const(b, C, 7, C['TMPN'])
    _lerr(b, C, 'PRE_BITS', C['TMPN'], C['BITS'])
    _lerr(b, C, 'PRE_VAL', C['TMPN'], C['VAL'])
    _br_consumir_var(b, C, C['BITS'])






def _fijar_lens_fijas(b, C):
    """Copia las longitudes fijas a LENS (288 litlen + 32 dist)."""

    B, L = C['B'], C['L']
    vals = []
    for i in range(288):
        if i < 144:
            v = 8
        elif i < 256:
            v = 9
        elif i < 280:
            v = 7
        else:
            v = 8
        vals.append(v)
    vals += [5] * 32

    pares = [(B['LENS'] - i, v) for i, v in enumerate(vals)]

    pares.sort()
    _init_secuencial(b, pares)


def _parsear_dinamica(b, C):
    """Lee cabecera de bloque dinámico y rellena LENS."""
    B, L = C['B'], C['L']

    _br_get_const(b, C, 5, C['HLIT'])
    b.add(C['HLIT'], 257)
    _br_get_const(b, C, 5, C['HDIST'])
    b.add(C['HDIST'], 1)
    _br_get_const(b, C, 4, C['HCLEN'])
    b.add(C['HCLEN'], 4)

    _limpiar_contiguo(b, L['LENS'], 320)



    for i in range(19):
        b.clear(B['SUBW'] - i)
    _poner(b, C['LENS_I'], 0, C['S6'])
    def lee_cl():
        _br_get_const(b, C, 3, C['VAL'])
        _lerr(b, C, 'ORDEN', C['LENS_I'], C['IDX'])
        _eerr(b, C, 'SUBW', C['IDX'], C['VAL'])
        b.add(C['LENS_I'], 1)
        b.sub(C['HCLEN'], 1)
    b.while_(C['HCLEN'], lee_cl)


    _poner(b, C['LENS_I'], 0, C['S6'])
    _poner(b, C['LOOPC'], 19, C['S6'])
    def mueve_cl():
        _lerr(b, C, 'SUBW', C['LENS_I'], C['VAL'])
        _eerr(b, C, 'LENS', C['LENS_I'], C['VAL'])
        b.add(C['LENS_I'], 1)
        b.sub(C['LOOPC'], 1)
    b.while_(C['LOOPC'], mueve_cl)
    _construir_tabla(b, C, 'PRE', 19, 7, 7, 128)

    _limpiar_contiguo(b, L['LENS'], 320)
    b.clear(C['TOTAL_LENS'])
    _sumar(b, C['TOTAL_LENS'], C['HLIT'])
    _sumar(b, C['TOTAL_LENS'], C['HDIST'])
    b.clear(C['LENS_I'])
    b.clear(C['PREV'])
    _poner(b, C['LOOPA'], 1, C['S6'])
    def bucle_lens():
        _decodificar_pre(b, C)

        _poner(b, C['REP'], 1, C['S6'])
        _poner(b, C['STEP'], 1, C['S6'])
        _poner(b, C['BCONST'], 16, C['S6'])
        def sim_lt_16():

            _eerr(b, C, 'LENS', C['LENS_I'], C['VAL'])
            b.add(C['LENS_I'], 1)
            b.clear(C['PREV'])
            _copia(b, C['VAL'], C['PREV'], C['S3'])
        _si_lt(b, C['VAL'], C['BCONST'], sim_lt_16)
        _poner(b, C['BCONST'], 16, C['S6'])
        def sim16():

            _br_get_const(b, C, 2, C['N0'])
            b.add(C['N0'], 3)
            b.clear(C['REP'])
            _copia(b, C['N0'], C['REP'], C['S3'])
            b.clear(C['STEP'])
        _si_igual(b, C['VAL'], 16, sim16)
        _poner(b, C['BCONST'], 17, C['S6'])
        def sim17():
            _br_get_const(b, C, 3, C['N0'])
            b.add(C['N0'], 3)
            b.clear(C['REP'])
            _copia(b, C['N0'], C['REP'], C['S3'])
            b.clear(C['PREV'])
            b.clear(C['STEP'])
        _si_igual(b, C['VAL'], 17, sim17)
        _poner(b, C['BCONST'], 18, C['S6'])
        def sim18():
            _br_get_const(b, C, 7, C['N0'])
            b.add(C['N0'], 11)
            b.clear(C['REP'])
            _copia(b, C['N0'], C['REP'], C['S3'])
            b.clear(C['PREV'])
            b.clear(C['STEP'])
        _si_igual(b, C['VAL'], 18, sim18)

        def repite():
            _ayuda_repetir_lens(b, C)
        _si_cero(b, C['STEP'], repite)


        _igual_celda(b, C['LENS_I'], C['TOTAL_LENS'], C['CMPFLAG'])
        _si_no_cero(b, C['CMPFLAG'], lambda: b.clear(C['LOOPA']))
    b.while_(C['LOOPA'], bucle_lens)


def _ayuda_repetir_lens(b, C):

    def paso():
        _eerr(b, C, 'LENS', C['LENS_I'], C['PREV'])
        b.add(C['LENS_I'], 1)
        b.sub(C['REP'], 1)

        _igual_celda(b, C['LENS_I'], C['TOTAL_LENS'], C['CMPFLAG'])
        def fin():
            b.clear(C['REP'])
            b.clear(C['LOOPA'])
        _si_no_cero(b, C['CMPFLAG'], fin)
    b.while_(C['REP'], paso)


def _bloque_almacenado(b, C):
    _br_alinear(b, C)
    _raw_byte(b, C, C['N0'])
    _raw_byte(b, C, C['N1'])
    b.clear(C['LEN'])
    _sumar(b, C['LEN'], C['N0'])
    _mul_const(b, C['TMPN'], C['N1'], 256)
    _sumar(b, C['LEN'], C['TMPN'])
    _raw_byte(b, C, C['N0'])
    _raw_byte(b, C, C['N1'])

    _poner(b, C['MODO_EMIT'], 1, C['S6'])
    _poner(b, C['FASE_SIG'], 3, C['S6'])
    def cero():
        _poner(b, C['FASE'], 3, C['S6'])
    def error_flujo():
        _poner(b, C['FASE'], 3, C['S6'])
    def no_cero():
        _poner(b, C['EMIT_CONT'], 1, C['S6'])
        _poner(b, C['FASE'], 2, C['S6'])
    def decide():
        _si_cero(b, C['FL_ESTADO'], no_cero)
        _si_no_cero(b, C['FL_ESTADO'], error_flujo)
    _si_cero(b, C['LEN'], cero)
    _si_no_cero(b, C['LEN'], decide)


def _consumidor(b, C, layout, consumir):
    if layout.get('buffer', False):
        b.clear(C['CONS_FLAG'])
        b.clear(C['S3'])
        b.copy(C['BUF_REST'], C['CONS_FLAG'], C['S3'])
        def hay():
            _eerr(b, C, 'BUF', C['BUF_IDX'], C['BYTE'])
            b.sub(C['BUF_IDX'], 1)
            b.sub(C['BUF_REST'], 1)
        def lleno():
            _poner(b, C['FL_ESTADO'], 2, C['S6'])
            b.clear(C['EMIT_CONT'])
            b.clear(C['ACTIVO'])
        _si_no_cero(b, C['CONS_FLAG'], hay)
        _si_cero(b, C['CONS_FLAG'], lleno)
    if consumir is not None:
        consumir(b, C)


def emitir_flate(b, *, consumir=None, buffer=True, cap=4096,
                 verificar_adler=False, entrada_mem=None, entrada_leer=None,
                 base_fis=0, max_entrada=None, reanudable=False,
                 iniciado=None, pausa=None, max_entrada_celda=None):
    """Añade a b el descompresor Flate streaming. Devuelve el layout.

    Con `reanudable=True` el código se puede invocar repetidamente para
    consumir la salida por trozos: la inicialización (tablas estáticas y
    cabecera) solo se emite si `iniciado`==0 (y lo marca), y el consumidor
    puede pedir una pausa poniendo `pausa`!=0 (y limpiando ACTIVO/EMIT_CONT);
    al volver se limpia `pausa`, se reactiva ACTIVO y se reanuda en la fase
    en que quedó el decodificador.  El trailer/residual final solo se ejecuta
    cuando no hay pausa.  `max_entrada_celda` (celda) fija FL_MAXIN en vez
    de un entero constante.  `consumir` debe encargarse de poner `pausa`.
    """
    if cap is None:
        cap = 4096
    if not buffer:
        cap_alloc = 0
    else:
        cap_alloc = cap
    C = _preparar_layout(cap_alloc, base_fis)
    if entrada_mem is not None:
        C['MEM'] = entrada_mem
    if entrada_leer is not None:
        C['ENTRADA'] = entrada_leer
    layout = dict(C)
    layout['buffer'] = bool(buffer)
    layout['cap'] = cap if buffer else 0
    layout['BUF_LOW'] = C['L_BUF'] if buffer else 0
    layout['BUF_CAP'] = cap if buffer else 0
    layout['BUF_BASE'] = C['B_BUF'] if buffer else 0
    layout['ESTADO'] = C['FL_ESTADO']
    layout['TOTAL'] = C['FL_TOTAL']
    layout['PUSH_N'] = C['PUSH_N']
    layout['PUSH_BASE'] = C['B_PUSH']
    layout['A'] = C['A']
    layout['LIBRE_BAJO'] = 2
    layout['LIBRE_ALTO'] = 97
    if verificar_adler:
        raise NotImplementedError('verificacion Adler-32 no implementada')

    if reanudable:
        assert iniciado is not None and pausa is not None

    def inicio():
        _inicializar_estaticas(b, C)
        for _n in ('FL_ESTADO', 'FL_TOTAL', 'PUSH_N', 'BR_AVAIL',
                   'BR_POS', 'BR_END', 'BR_BOFF'):
            b.clear(C[_n])

        _poner(b, C['FL_LEIDOS'], 0, C['S6'])
        if max_entrada_celda is not None:
            b.clear(C['TMPN'])
            _copia(b, max_entrada_celda, C['TMPN'], C['S3'])
            b.clear(C['FL_MAXIN'])
            _copia(b, C['TMPN'], C['FL_MAXIN'], C['S3'])
            b.clear(C['TMPN'])
        else:
            _poner(b, C['FL_MAXIN'],
                   tarjetas.LIMITE_FLATE_ENTRADA if max_entrada is None
                   else int(max_entrada), C['S6'])
        _poner(b, C['BR_LIM'], 256, C['S6'])
        _poner(b, C['W'], 0, C['S6'])
        _poner(b, C['W2'], 32768, C['S6'])
        if buffer:
            _poner(b, C['BUF_IDX'], cap - 1, C['S6'])
            _poner(b, C['BUF_REST'], cap, C['S6'])

        b.clear(C['MODO_ZLIB'])
        _entrada_byte(b, C, C['N0'])
        _entrada_byte(b, C, C['N1'])

        def comprueba_n1():

            b.clear(C['CMPFLAG'])
            for v in (0x01, 0x5E, 0x9C, 0xDA):
                _si_igual(b, C['N1'], v,
                          lambda: _poner(b, C['CMPFLAG'], 1, C['S6']))
            _si_no_cero(b, C['CMPFLAG'],
                        lambda: _poner(b, C['MODO_ZLIB'], 1, C['S6']))
        _poner(b, C['BCONST'], 0x78, C['S6'])
        _si_igual_celda(b, C['N0'], C['BCONST'], comprueba_n1)
        def no_zlib():

            _push_byte(b, C, C['N1'])
            _push_byte(b, C, C['N0'])
        _si_cero(b, C['MODO_ZLIB'], no_zlib)

        _poner(b, C['FASE'], 0, C['S6'])
        _poner(b, C['ACTIVO'], 1, C['S6'])
        if reanudable:
            _poner(b, iniciado, 1, C['S6'])

    if reanudable:
        b.clear(C['S4'])
        b.clear(C['S3'])
        b.not_(iniciado, C['S4'], C['S3'])
        b.if_(C['S4'], inicio)

        def reanuda():
            b.clear(pausa)
            _poner(b, C['ACTIVO'], 1, C['S6'])
            _si_no_cero(b, C['LEN'],
                        lambda: _poner(b, C['EMIT_CONT'], 1, C['S6']))
        _si_no_cero(b, pausa, reanuda)
    else:
        inicio()

    def caso0():
        _br_get_const(b, C, 1, C['BFINAL'])
        _br_get_const(b, C, 2, C['BTYPE'])
        b.clear(C['TIPO_TABLA'])
        def almacenado():
            _bloque_almacenado(b, C)
        _si_igual(b, C['BTYPE'], 0, almacenado)
        def fijo():
            _fijar_lens_fijas(b, C)
            _poner(b, C['LENS_OFF'], 288, C['S6'])
            _poner(b, C['TIPO_TABLA'], 1, C['S6'])
        _si_igual(b, C['BTYPE'], 1, fijo)
        def dinamico():
            _parsear_dinamica(b, C)
            b.clear(C['LENS_OFF'])
            _sumar(b, C['LENS_OFF'], C['HLIT'])
            _poner(b, C['TIPO_TABLA'], 2, C['S6'])
        _si_igual(b, C['BTYPE'], 2, dinamico)
        def invalido():
            _poner(b, C['FL_ESTADO'], 1, C['S6'])
            b.clear(C['ACTIVO'])
        _si_igual(b, C['BTYPE'], 3, invalido)

        def construye():
            b.clear(C['NSYMS'])
            _poner(b, C['NSYMS'], 288, C['S6'])
            def es_din():
                b.clear(C['NSYMS'])
                _sumar(b, C['NSYMS'], C['HLIT'])
            _si_igual(b, C['TIPO_TABLA'], 2, es_din)
            _construir_tabla(b, C, 'LL', 288, 9, 15, 852, nsyms_cell=C['NSYMS'])
            _construir_tabla(b, C, 'D', 32, 6, 15, 592, lens_off=C['LENS_OFF'])
            _poner(b, C['FASE'], 1, C['S6'])
        _si_no_cero(b, C['TIPO_TABLA'], construye)

    def caso1():
        _decodificar_ll(b, C)
        b.clear(C['CL_ORIG'])
        _copia(b, C['CL'], C['CL_ORIG'], C['S3'])
        def literal():
            b.clear(C['BYTE'])
            _copia(b, C['VAL'], C['BYTE'], C['S3'])
            _poner(b, C['LEN'], 1, C['S6'])
            _poner(b, C['MODO_EMIT'], 0, C['S6'])
            _poner(b, C['EMIT_CONT'], 1, C['S6'])
            _poner(b, C['FASE_SIG'], 1, C['S6'])
            _poner(b, C['FASE'], 2, C['S6'])
        _si_igual(b, C['CL_ORIG'], 1, literal)
        def eob():
            _poner(b, C['FASE'], 3, C['S6'])
        _si_igual(b, C['CL_ORIG'], 2, eob)
        def largo():

            b.clear(C['EXTRA'])
            _sumar(b, C['EXTRA'], C['OP'])
            b.sub(C['EXTRA'], 16)
            _br_get_var(b, C, C['EXTRA'], C['TMPN'])
            b.clear(C['LEN'])
            _sumar(b, C['LEN'], C['VAL'])
            _sumar(b, C['LEN'], C['TMPN'])
            _decodificar_dist(b, C)
            b.clear(C['BRANCH_F'])
            _igual(b, C['CL'], 4, C['BRANCH_F'])
            def dist_ok():
                b.clear(C['EXTRA'])
                _sumar(b, C['EXTRA'], C['DOP'])
                b.sub(C['EXTRA'], 16)
                _br_get_var(b, C, C['EXTRA'], C['TMPN'])
                b.clear(C['DIST'])
                _sumar(b, C['DIST'], C['DVAL'])
                _sumar(b, C['DIST'], C['TMPN'])
                b.clear(C['SRC'])
                _copia(b, C['W2'], C['SRC'], C['S3'])
                _restar(b, C['SRC'], C['DIST'])
                _poner(b, C['MODO_EMIT'], 2, C['S6'])
                _poner(b, C['EMIT_CONT'], 1, C['S6'])
                _poner(b, C['FASE_SIG'], 1, C['S6'])
                _poner(b, C['FASE'], 2, C['S6'])
            def dist_mal():
                _poner(b, C['FL_ESTADO'], 1, C['S6'])
                b.clear(C['ACTIVO'])
            _si_no_cero(b, C['BRANCH_F'], dist_ok)
            _si_cero(b, C['BRANCH_F'], dist_mal)
        _si_igual(b, C['CL_ORIG'], 4, largo)
        def malo():
            _poner(b, C['FL_ESTADO'], 1, C['S6'])
            b.clear(C['ACTIVO'])
        _si_igual(b, C['CL_ORIG'], 0, malo)

    def caso2():
        def emite_uno():
            def almacenado_byte():
                _raw_byte(b, C, C['BYTE'])
            _si_igual(b, C['MODO_EMIT'], 1, almacenado_byte)
            def copia_byte():
                _lerr(b, C, 'WIN', C['SRC'], C['BYTE'])
                b.add(C['SRC'], 1)
                _poner(b, C['BCONST'], 65536, C['S6'])
                def wrap_src():
                    b.clear(C['SRC'])
                _si_igual_celda(b, C['SRC'], C['BCONST'], wrap_src)
            _si_igual(b, C['MODO_EMIT'], 2, copia_byte)
            _eerr(b, C, 'WIN', C['W'], C['BYTE'])
            _eerr(b, C, 'WIN', C['W2'], C['BYTE'])
            _consumidor(b, C, layout, consumir)
            b.add(C['W'], 1)
            b.add(C['W2'], 1)
            _poner(b, C['BCONST'], 32768, C['S6'])
            def wrap_w():
                b.clear(C['W'])
                _poner(b, C['W2'], 32768, C['S6'])
            _si_igual_celda(b, C['W'], C['BCONST'], wrap_w)
            b.add(C['FL_TOTAL'], 1)
            b.sub(C['LEN'], 1)
            _si_cero(b, C['LEN'], lambda: b.clear(C['EMIT_CONT']))
        b.while_(C['EMIT_CONT'], emite_uno)

        def avanza_fase():
            b.clear(C['FASE'])
            _sumar(b, C['FASE'], C['FASE_SIG'])
        if reanudable:
            # Si el consumidor pidio pausa (buffer lleno) no se avanza de
            # fase: al reanudar se retoma caso2 (los bytes pendientes de LEN
            # o el paso a FASE_SIG si LEN quedo a cero).
            _si_cero(b, pausa, avanza_fase)
        else:
            avanza_fase()

    def caso3():
        def final():
            b.clear(C['ACTIVO'])
        _si_no_cero(b, C['BFINAL'], final)
        def errores():
            b.clear(C['ACTIVO'])
        _si_no_cero(b, C['FL_ESTADO'], errores)
        def siguiente():
            _poner(b, C['FASE'], 0, C['S6'])
        _si_cero(b, C['ACTIVO'], lambda: None)


        b.clear(C['CMPFLAG'])
        _copia(b, C['ACTIVO'], C['CMPFLAG'], C['S3'])
        _si_no_cero(b, C['CMPFLAG'], siguiente)

    def despacho():
        b.clear(C['FDISP'])
        _copia(b, C['FASE'], C['FDISP'], C['S3'])
        _si_igual(b, C['FDISP'], 0, caso0)
        _si_igual(b, C['FDISP'], 1, caso1)
        _si_igual(b, C['FDISP'], 2, caso2)
        _si_igual(b, C['FDISP'], 3, caso3)
    b.while_(C['ACTIVO'], despacho)


    def finaliza():
        def trailer():
            _br_alinear(b, C)
            _poner(b, C['TMPN'], 4, C['S6'])
            def byte_trailer():
                _raw_byte(b, C, C['TMPB'])
                b.sub(C['TMPN'], 1)
            b.while_(C['TMPN'], byte_trailer)
        def trailer_si_ok():
            _si_no_cero(b, C['MODO_ZLIB'], trailer)
        _si_igual(b, C['FL_ESTADO'], 0, trailer_si_ok)

        def devolver_residual():
            _poner(b, C['BCONST'], 8, C['S6'])
            _lt(b, C['BR_AVAIL'], C['BCONST'], C['AUX3'])
            def hay1():
                _drenar_byte_cola(b, C, C['AUX1'])
                _poner(b, C['BCONST'], 8, C['S6'])
                _lt(b, C['BR_AVAIL'], C['BCONST'], C['AUX4'])
                def hay2():
                    _drenar_byte_cola(b, C, C['AUX2'])
                    _push_byte(b, C, C['AUX2'])
                b.clear(C['CMPFLAG'])
                _es_cero(b, C['AUX4'], C['CMPFLAG'])
                _si_no_cero(b, C['CMPFLAG'], hay2)
                _push_byte(b, C, C['AUX1'])

            b.clear(C['CMPFLAG'])
            _es_cero(b, C['AUX3'], C['CMPFLAG'])
            _si_no_cero(b, C['CMPFLAG'], hay1)
        _br_alinear(b, C)
        devolver_residual()
    if reanudable:
        _si_cero(b, pausa, finaliza)
    else:
        finaliza()
    return layout


def emitir_leer_byte(b, layout, out):
    """Emite en b la lectura de un byte (pushback o stdin) en la celda out."""
    C_global.clear()
    C_global.update(layout)
    _entrada_byte(b, layout, out)


def celda_buffer(layout, i):
    """Dirección física del byte i del buffer de salida (modo buffer)."""
    assert layout.get('buffer')
    return layout['BUF_LOW'] + i


def leer_buffer(layout, i):
    return celda_buffer(layout, i)


def emitir_volcado(b, layout):
    """Añade a b código que imprime los TOTAL bytes del buffer en orden."""
    C = layout

    idx = C['N0']
    out = C['N1']
    b.clear(idx)
    b.clear(C['S0'])


    b.clear(C['LOOPL'])
    _poner(b, C['S0'], 0, C['S6'])

    _copia(b, C['FL_TOTAL'], C['LOOPL'], C['S3'])

    _poner(b, C['N0'], C['BUF_CAP'] - 1, C['S6'])
    def corpo():
        indice.leer_idx(b, corredor=C['A'], base=C['B_BUF'], idx=C['N0'],
                        out=C['N1'], tmp=C['COR_TMP'])
        b.at(C['N1'])
        b.emit('.')
        b.sub(C['N0'], 1)
        b.sub(C['LOOPL'], 1)
    b.while_(C['LOOPL'], corpo)
