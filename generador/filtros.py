"""Filtros de stream PDF en Brainfuck puro con acceso indexado O(1).

Genera programas Brainfuck de ocho órdenes y celdas de 64 bits con
`bfasm.BF`; las matrices usan el dialecto de `indice.py` (para `bf2c.py`) y
los buffers contiguos se leen y escriben con las secuencias canónicas del
corredor derecho.  Todos los filtros trabajan sobre buffers en la cinta:
entrada contigua `src[0..L-1]`, longitud de entrada en la celda `src_len`,
salida contigua `dst[0..N-1]` y longitud de salida escrita en la celda
`out_len`.

API pública:
  - `emitir_jbig2(b, *, src, dst, src_len, out_len, work, cap=4096, mmr=False, mmr_columns=16, mmr_rows=16)` (JBIG2Decode, ver jbig2_bf.py)
  - `emitir_jpx_bf(b, *, parametros=None, **kw)` y `emitir_jpxdecode_bf(...)` (JPXDecode, puente de jpx.py)
  - `emitir_asciihex(b, *, src, dst, src_len, out_len, work, cap=4096)`
  - `emitir_ascii85(b, *, src, dst, src_len, out_len, work, cap=4096)`
  - `emitir_runlength(b, *, src, dst, src_len, out_len, work, cap=4096)`
  - `emitir_lzw(b, *, src, dst, src_len, out_len, work, cap=4096,
               early_change=True)`
  - `emitir_predictor(b, *, predictor, colors=1, columns=1, bits=8,
                     src, dst, src_len, out_len, work, cap=4096)`
  - `tamano_trabajo(filtro, *, cap=4096, **params)`: número mínimo de
    celdas que debe ocupar la zona `work`.
  - `disposicion(filtro, *, work=0, cap=4096, **params)`: diccionario con
    las direcciones de estado internas y `TAM_TRABAJO`.

Contrato común:
  - `src` y `dst` son direcciones físicas de buffers contiguos y disjuntos;
    todos los buffers y celdas de longitud deben quedar por debajo de
    `work`.  `work` es una zona contigua de al menos `tamano_trabajo`
    celdas; su interior se destruye y conviene que esté a cero al empezar
    (los escalares y tablas se inicializan en cada filtro).
  - `src_len` es la dirección de una celda con el número de bytes de
    entrada (se conserva); `out_len` es la dirección de una celda donde se
    escribe el número de bytes de salida.
  - `cap` es una cota superior de la longitud de entrada y de la longitud
    de salida que el filtro puede direccionar.  Reserva el pasillo del
    corredor derecho y el límite de seguridad de la salida.  Si la entrada
    o la salida superan `cap`, el comportamiento no está definido.
  - Para encadenar filtros se usan buffers alternos por debajo de la misma
    `work` o de zonas distintas, pasando la celda de longitud de un filtro
    como `src_len` del siguiente.

Filtros y parámetros:
  - `ASCIIHexDecode`: pares hexadecimales, ignora espacios y controles
    blancos PDF, termina en `>` o al agotar la entrada; un dígito impar se
    completa con 0.  Un carácter que no sea espacio, hexadecimal o `>` se
    trata como fin de datos.
  - `ASCII85Decode`: dígitos `!`..`u` en grupos de 5, `z` en frontera de
    grupo como cuatro ceros, espacios ignorados y fin en `~>` (o `~`).
    Los grupos parciales se completan con `u` y producen n-1 bytes.
  - `RunLengthDecode`: longitudes 0..127 copian 1..128 literales, 129..255
    repiten 257-longitud veces el byte siguiente, 128 es fin de datos.
  - `LZWDecode`: códigos MSB-first de 9..12 bits, tabla de prefijos y
    sufijos con acceso indexado, códigos Clear 256 y EOD 257.  Con
    `early_change=True` (valor PDF por defecto) el ancho crece al llegar a
    511, 1023 y 2047 entradas; con `False`, a 512, 1024 y 2048.
  - `Predictor`: `predictor=2` es TIFF horizontal (8 bits por componente);
    `predictor=10..14` aplica a cada fila PNG None, Sub, Up, Average o
    Paeth sin byte de tipo; `predictor=15` lee el byte de tipo 0..4 al
    principio de cada fila.  `colors` es `/Colors` (componentes por píxel),
    `columns` es `/Columns` y `bits` debe ser 8 (`/BitsPerComponent`).

Requisitos del BF: las funciones de emisión esperan un `bfasm.BF` plano
(`arena=None`, `mapa=None`, `hueco=False`, `solo=False`), con celdas de 64
bits y los ocho órdenes estándar; el código está pensado para `bf2c.py`
(los filtros no usan `,` ni `.`, así que `--mas-uno` no les afecta).
`layout` contiene las direcciones físicas del estado, las matrices
`B[nombre]`, `L[nombre]`, `N[nombre]`, los corredores `R` y `A`, y
`TAM_TRABAJO`.

Conexión con `pdfparse.py`:
  `pdfparse.py` mantiene el PDF en una arena con paso 2 (`b.arena`), pero
  estos filtros usan celdas físicas contiguas en un BF plano.  En la fase
  de stream actual, tras localizar `stream` y `/Length` (o `/Filter` y
  `/DecodeParms`), se puede reservar una zona física libre de la cinta para
  los dos buffers alternos, las celdas de longitud y `work` (por ejemplo,
  `src`, `dst`, `len_a`, `len_b` y `work` con `dst = src + cap + 8`,
  `work = dst + 2 * cap + 16`), copiar los bytes desde la arena a `src`
  con `dyn_leer`/`dyn_escribir` como ya hacen `comprimido` y `plano`, y
  guardar `arena = b.arena; b.arena = None` durante las llamadas a
  `emitir_asciihex`, `emitir_ascii85`, `emitir_runlength`, `emitir_lzw` y
  `emitir_predictor` (bfasm sigue llevando `b.pos` físico y así las
  direcciones de `layout` son físicas); después se restaura `b.arena`.  Se
  encadenan los filtros en el orden de `/Filter` alternando `src`/`dst` y
  pasando la celda de longitud de salida como `src_len` del siguiente; si
  hay `/DecodeParms`, `Predictor` distinto de 1 se aplica al final con
  `emitir_predictor(predictor=..., colors=..., columns=..., bits=...)`.
  Con `/Filter /FlateDecode` se sigue usando `inflate.py` (o `flate.py`);
  si el filtro es un array, `FlateDecode` va en su posición del array y su
  salida continúa con los filtros siguientes.  Tras el último filtro se
  copia `dst[0..out_len-1]` a la matriz de contenido indexada
  (`CONT_A`/`CONT_BASE`) o a la zona de imagen y se actualiza `CLEN`.  Para leer `/Filter` en array hay que recorrer los
  nombres entre `[` y `]` en orden; para `/DecodeParms` hay que buscar
  `/Predictor`, `/Colors`, `/Columns` y `/BitsPerComponent` en el diccionario
  o array correspondiente (valores por defecto: Predictor 1, Colors 1,
  Columns 1, BitsPerComponent 8; EarlyChange 1 en LZW).

Límites conocidos:
  - Se admiten streams válidos de PDF; no hay recuperación de errores ni
    sincronización tras datos corruptos.  Una entrada truncada puede leer
    más allá de `src_len` o desbordar el contador de bytes restantes.
  - `Predictor` solo admite 8 bits por componente; `bits != 8` lanza
    `NotImplementedError`; no implementa predictor 1 (se puede omitir el
    filtro).  La fila debe caber en `cap`.
  - LZW solo admite EarlyChange 0 o 1 (`early_change=True` o `False`); no
    valida tablas corruptas ni códigos mayores que el siguiente código
    libre, y si la tabla llega a 4096 entradas sin un código Clear puede
    escribir fuera de las matrices.
  - ASCII85 con grupos cuyo valor exceda 2^32-1 se reduce módulo 2^32.
  - El BF generado es válido con ocho órdenes, pero está pensado para
    `bf2c.py`: sin el reconocimiento de `indice.py` los accesos indexados
    son lineales en el índice.
"""

from bfasm import BF
import indice

TABLAS = {
    'MOD256': [i & 255 for i in range(512)],
    'MITAD': [i >> 1 for i in range(512)],
    'NEG255': [255 - i for i in range(256)],
    'ABS': [abs(i - 255) for i in range(511)],
    'NEG510': [510 - i for i in range(511)],
    'LE510': [1 if i <= 510 else 0 for i in range(1021)],
    'PC': [abs(i - 510) for i in range(1021)],
    'GE256': [1 if i >= 256 else 0 for i in range(4096)],
    'HEXVAL': [
        (i - 48) if 48 <= i <= 57 else
        (i - 55) if 65 <= i <= 70 else
        (i - 87) if 97 <= i <= 102 else 0
        for i in range(256)],
    'HEXCLASE': [
        0 if (48 <= i <= 57 or 65 <= i <= 70 or 97 <= i <= 102) else
        1 if i in (0, 9, 10, 12, 13, 32) else
        2 if i == 62 else 3
        for i in range(256)],
    'A85VAL': [(i - 33) if 33 <= i <= 117 else 0 for i in range(256)],
    'A85TIPO': [
        0 if 33 <= i <= 117 else
        1 if i in (0, 9, 10, 12, 13, 32) else
        2 if i == 122 else 3 if i == 126 else 4
        for i in range(256)],
    'DIV85': [(85 * i) // 256 for i in range(256)],
    'MOD85': [(85 * i) % 256 for i in range(256)],
    'MAY256': [1 if i >= 256 else 0 for i in range(512)],
    'MSB': [i >> 7 for i in range(256)],
    'SHIFTL': [(i << 1) & 255 for i in range(256)],
    'RLTIPO': [
        0 if i <= 127 else 1 if i == 128 else 2 for i in range(256)],
    'RLCUENTA': [
        (i + 1) if i <= 127 else 0 if i == 128 else (257 - i)
        for i in range(256)],
}

SCRATCH = ['S0', 'S1', 'S2', 'S3', 'S4', 'S5', 'S6']
BANDERAS = ['F%d' % i for i in range(16)]

TABLAS_HEX = [('HEXVAL', 256), ('HEXCLASE', 256)]
TABLAS_A85 = [('A85VAL', 256), ('A85TIPO', 256), ('DIV85', 256),
              ('MOD85', 256), ('MAY256', 512)]
TABLAS_RL = [('RLTIPO', 256), ('RLCUENTA', 256)]
TABLAS_LZW = [('MSB', 256), ('SHIFTL', 256), ('GE256', 4096), ('PRE', 4096), ('SUF', 4096), ('PILA', 4096)]

ESCALARES_HEX = ['POS', 'REST', 'PEND', 'NIB', 'OUT', 'BYTE', 'CLASE',
                 'DIG', 'X']
ESCALARES_A85 = ['POS', 'REST', 'CNT', 'OUT', 'BYTE', 'TIPO', 'DIG',
                 'B0', 'B1', 'B2', 'B3', 'CARRY', 'Q', 'RES', 'NPAR', 'K']
ESCALARES_RL = ['POS', 'REST', 'OUT', 'BYTE', 'CLASE', 'CUENTA', 'CNT',
                'V']
ESCALARES_LZW = [
    'POS', 'REST', 'OUT', 'CURBYTE', 'NBITS', 'WIDTH', 'UMBRAL', 'CODE',
    'BIT', 'NEXT', 'PREV', 'PREV_VALID', 'PREV_FIRST', 'FIRST',
    'TRAZA', 'SP', 'VAL', 'ESPC', 'SEGUIR', 'K', 'ESDATO',
    'TMPA', 'TMPB', 'TMPC', 'TMPD', 'TMPE']
ESCALARES_PRED = [
    'REST', 'INPOS', 'OUT', 'FILA', 'FILA_PREV', 'IZQ', 'ARR', 'ARRIZ',
    'CNT', 'CNTA', 'CNTB', 'J', 'RAW', 'RECON', 'PRED', 'FILTRO',
    'NSIN', 'HAYUP', 'VAL', 'X', 'VA', 'VB', 'VC', 'PA', 'PB', 'PC',
    'I1', 'I2', 'S', 'FL',
    'FD', 'TMPA', 'TMPB', 'TMPC', 'TMPD', 'TMPE', 'TMPF',
    'TIPO', 'PNGF']


def _layout(work, cap, escalares, arrays):
    C = {'work': work, 'R': work, 'cap': cap}
    nombres = list(SCRATCH) + list(BANDERAS) + list(escalares)
    ocupado = work + 1 + cap + 16
    C['ESC_LOW'] = ocupado
    C['_TODOS'] = nombres
    for nombre in nombres:
        C[nombre] = ocupado
        ocupado += 1
    max_idx = 0
    for nombre, tam in arrays:
        if tam - 1 > max_idx:
            max_idx = tam - 1
    A = ocupado + max_idx + 4
    C['A'] = A
    C['COR_TMP'] = A + 1
    low = A + 4
    C['B'] = {}
    C['L'] = {}
    C['N'] = {}
    for nombre, tam in arrays:
        C['L'][nombre] = low
        C['B'][nombre] = low + tam - 1
        C['N'][nombre] = tam
        low += tam
    C['TAM_TRABAJO'] = low - work + 1
    return C


def _disposicion_interna(filtro, work, cap, params):
    if filtro in ('jbig2', 'JBIG2Decode', 'jbig2decode'):
        import jbig2_bf as _jbf
        return _jbf.disposicion_jbig2_bf(
            max(int(work), 8), cap=cap, mmr=bool(params.get('mmr', False)),
            mmr_columns=int(params.get('mmr_columns', 16)),
            mmr_rows=int(params.get('mmr_rows', 16)))
    if filtro in ('jpx', 'jpxdecode', 'JPXDecode'):
        import jpx as _jpx
        return _jpx.disposicion_jpx_bf(work=work, cap=cap, **params)
    if filtro == 'asciihex':
        return _layout(work, cap, ESCALARES_HEX, TABLAS_HEX)
    if filtro == 'ascii85':
        return _layout(work, cap, ESCALARES_A85, TABLAS_A85)
    if filtro == 'runlength':
        return _layout(work, cap, ESCALARES_RL, TABLAS_RL)
    if filtro == 'lzw':
        return _layout(work, cap, ESCALARES_LZW, TABLAS_LZW)
    if filtro == 'predictor':
        predictor = params.get('predictor')
        colors = params.get('colors', 1)
        columns = params.get('columns', 1)
        bits = params.get('bits', 8)
        if bits != 8:
            raise NotImplementedError('solo se admite BitsPerComponent 8')
        if colors < 1 or columns < 1:
            raise ValueError('colors y columns deben ser positivos')
        if predictor not in (2, 10, 11, 12, 13, 14, 15):
            raise ValueError('predictor no soportado')
        tablas = [('MOD256', 512)]
        if predictor in (13, 15):
            tablas.append(('MITAD', 512))
        if predictor in (14, 15):
            tablas.extend([
                ('NEG255', 256), ('ABS', 511), ('NEG510', 511),
                ('LE510', 1021), ('PC', 1021)])
        return _layout(work, cap, ESCALARES_PRED, tablas)
    raise ValueError('filtro desconocido: %r' % (filtro,))


def disposicion(filtro, *, work=0, cap=4096, **params):
    """Devuelve el mapa de celdas de estado, matrices y corredores."""
    return _disposicion_interna(filtro, work, cap, params)


def tamano_trabajo(filtro, *, cap=4096, **params):
    """Número mínimo de celdas contiguas que necesita la zona `work`."""
    return _disposicion_interna(filtro, 0, cap, params)['TAM_TRABAJO']


def _comprobar_bf(b):
    # Los emisores necesitan celdas planas (no arena) y direcciones lineales
    # por debajo de LINEAL_LOG; se permite `solo=True` porque en la pasada de
    # layout de pdfparse los emisores no emiten órdenes (solo cuentan saltos).
    if b.arena is not None or b.hueco:
        raise ValueError('filtros.py requiere un BF plano sin arena, '
                         'sin hueco (solo=True admisible para layout)')


def _iniciar(b, C):
    for nombre in C['_TODOS']:
        b.clear(C[nombre])


def _poner_local(b, C, addr, val, tmp):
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


def _poner(b, C, addr, val):
    _poner_local(b, C, addr, val, C['S0'])


def _init_tabla(b, C, nombre, valores):
    assert len(valores) == C['N'][nombre]
    tam = C['N'][nombre]
    low = C['L'][nombre]
    for pos in range(tam):
        i = tam - 1 - pos
        _poner_local(b, C, low + pos, valores[i], low + pos + 1)


def _init_tablas(b, C, tablas):
    nombres = sorted(tablas, key=lambda n: C['L'][n])
    for nombre in nombres:
        _init_tabla(b, C, nombre, TABLAS[nombre])


def _copiar(b, C, dst, src):
    b.clear(dst)
    b.clear(C['S0'])
    b.copy(src, dst, C['S0'])


def _sumar(b, C, dst, src):
    b.clear(C['S0'])
    b.copy(src, dst, C['S0'])


def _restar(b, C, dst, src):
    _copiar(b, C, C['S1'], src)
    b.while_(C['S1'], lambda: (b.sub(C['S1'], 1), b.sub(dst, 1)))


def _sumar_const(b, C, dst, n):
    if n <= 200:
        b.add(dst, n)
    else:
        _poner(b, C, C['S1'], n)
        _sumar(b, C, dst, C['S1'])


def _restar_const(b, C, dst, n):
    if n <= 200:
        b.sub(dst, n)
    else:
        _poner(b, C, C['S1'], n)
        b.while_(C['S1'], lambda: (b.sub(C['S1'], 1), b.sub(dst, 1)))


def _es_cero(b, C, a, out):
    b.clear(C['S2'])
    b.clear(C['S0'])
    b.copy(a, C['S2'], C['S0'])
    b.set(out, 1)
    b.if_(C['S2'], lambda: b.clear(out))


def _no_cero(b, C, a, out):
    _es_cero(b, C, a, C['S5'])
    b.set(out, 1)
    b.if_(C['S5'], lambda: b.clear(out))


def _igual_const(b, C, a, val, out):
    if indice.igual_k(b, a, val, out, C['S3'], C['S2'], C['S0']):
        return
    _copiar(b, C, C['S3'], a)
    _restar_const(b, C, C['S3'], val)
    _es_cero(b, C, C['S3'], out)
    b.clear(C['S3'])


def _igual_celda(b, C, a, c, out):
    if indice.igual(b, a, c, out, C['S3'], C['S4'], C['S2'], C['S0']):
        return
    _copiar(b, C, C['S3'], a)
    _copiar(b, C, C['S4'], c)
    _restar(b, C, C['S3'], C['S4'])
    _es_cero(b, C, C['S3'], out)
    b.clear(C['S3'])
    b.clear(C['S4'])


def _mul_const(b, C, dst, src, k):
    _copiar(b, C, C['S5'], src)
    b.clear(dst)
    b.while_(C['S5'], lambda: (b.sub(C['S5'], 1), b.add(dst, k)))


def _leer_arr(b, C, nombre, idx, out):
    indice.leer_idx(b, corredor=C['A'], base=C['B'][nombre], idx=idx,
                    out=out, tmp=C['COR_TMP'])


def _escribir_arr(b, C, nombre, idx, val):
    indice.escribir_idx(b, corredor=C['A'], base=C['B'][nombre], idx=idx,
                        val=val, tmp=C['COR_TMP'])


def _leer_buf(b, C, basebuf, idx, out):
    R = C['R']
    tmp = C['S6']
    if indice._directo(b, False, basebuf, idx, out, tmp, 1):
        return
    K = basebuf - R - 1
    b.clear(tmp)
    b.clear(R)
    b.copy(idx, R, tmp)
    b.add(R, 1)
    b.at(R)
    b.emit(indice._lectura_der(K))
    b.clear(out)
    b.copy(R, out, tmp)
    b.clear(R)


def _escribir_buf(b, C, basebuf, idx, val):
    R = C['R']
    tmp = C['S6']
    if indice._directo(b, True, basebuf, idx, val, tmp, 1):
        return
    K = basebuf - R - 1
    b.clear(tmp)
    b.clear(R)
    b.copy(idx, R, tmp)
    b.add(R, 1)
    b.clear(R + 2)
    b.copy(val, R + 2, tmp)
    b.at(R)
    b.emit(indice._escritura_der(K))


def _guardar_longitud(b, C, out_len, fuente):
    b.clear(out_len)
    b.clear(C['S0'])
    b.copy(fuente, out_len, C['S0'])


def _preparar_cupo(b, C, cap):
    # F15 guarda la cota de salida (los emisores no usan F15).
    _poner(b, C, C['F15'], cap)


def _hay_cupo(b, C, ok):
    b.lt(C['OUT'], C['F15'], ok, C['S3'], C['S4'], C['S5'],
         scratch=C['S6'])


def emitir_jbig2(b, *, src, dst, src_len, out_len, work, cap=4096,
                 mmr=False, mmr_columns=16, mmr_rows=16):
    """Emisor BF de ``JBIG2Decode`` (delega en ``jbig2_bf.emitir_jbig2_bf``).

    Mismo contrato que el resto de filtros; la salida es 1 bpc empaquetada
    MSB-first en convención PDF (1 = blanco), lista para ``ImageMask`` o
    DeviceGray de 1 bpc.  Ver ``jbig2_bf.py`` para cobertura y límites.
    """
    import jbig2_bf as _jbf
    _comprobar_bf(b)
    return _jbf.emitir_jbig2_bf(
        b, src=src, dst=dst, src_len=src_len, out_len=out_len, work=work,
        cap=cap, mmr=mmr, mmr_columns=mmr_columns, mmr_rows=mmr_rows)


emitir_jbig2decode = emitir_jbig2


def emitir_asciihex(b, *, src, dst, src_len, out_len, work, cap=4096):
    """Añade a `b` el filtro ASCIIHexDecode; devuelve su `layout`."""
    _comprobar_bf(b)
    C = _disposicion_interna('asciihex', work, cap, {})
    _iniciar(b, C)
    _init_tablas(b, C, ['HEXVAL', 'HEXCLASE'])
    _copiar(b, C, C['REST'], src_len)

    def cuerpo():
        _leer_buf(b, C, src, C['POS'], C['BYTE'])
        b.add(C['POS'], 1)
        b.sub(C['REST'], 1)
        _leer_arr(b, C, 'HEXCLASE', C['BYTE'], C['CLASE'])
        _leer_arr(b, C, 'HEXVAL', C['BYTE'], C['DIG'])

        def cuerpo_hex():
            _es_cero(b, C, C['PEND'], C['F0'])
            _no_cero(b, C, C['PEND'], C['F1'])

            def poner_nib():
                _copiar(b, C, C['NIB'], C['DIG'])
                b.set(C['PEND'], 1)

            def emitir_par():
                _mul_const(b, C, C['X'], C['NIB'], 16)
                _sumar(b, C, C['X'], C['DIG'])
                _escribir_buf(b, C, dst, C['OUT'], C['X'])
                b.add(C['OUT'], 1)
                b.set(C['PEND'], 0)

            b.if_(C['F0'], poner_nib)
            b.if_(C['F1'], emitir_par)

        _igual_const(b, C, C['CLASE'], 0, C['F2'])
        b.if_(C['F2'], cuerpo_hex)

        def fin():
            b.set(C['REST'], 0)

        _igual_const(b, C, C['CLASE'], 2, C['F2'])
        b.if_(C['F2'], fin)
        _igual_const(b, C, C['CLASE'], 3, C['F2'])
        b.if_(C['F2'], fin)

    b.while_(C['REST'], cuerpo)

    def impar():
        _mul_const(b, C, C['X'], C['NIB'], 16)
        _escribir_buf(b, C, dst, C['OUT'], C['X'])
        b.add(C['OUT'], 1)

    _no_cero(b, C, C['PEND'], C['F0'])
    b.if_(C['F0'], impar)
    _guardar_longitud(b, C, out_len, C['OUT'])
    return C


def emitir_runlength(b, *, src, dst, src_len, out_len, work, cap=4096):
    """Añade a `b` el filtro RunLengthDecode; devuelve su `layout`."""
    _comprobar_bf(b)
    C = _disposicion_interna('runlength', work, cap, {})
    _iniciar(b, C)
    _init_tablas(b, C, ['RLTIPO', 'RLCUENTA'])
    _preparar_cupo(b, C, cap)
    _copiar(b, C, C['REST'], src_len)

    def literal():
        _copiar(b, C, C['CNT'], C['CUENTA'])
        b.while_(C['CNT'], lambda: literal_uno())

    def literal_uno():
        _leer_buf(b, C, src, C['POS'], C['BYTE'])
        b.add(C['POS'], 1)
        b.sub(C['REST'], 1)
        _hay_cupo(b, C, C['F14'])
        def escribe():
            _escribir_buf(b, C, dst, C['OUT'], C['BYTE'])
            b.add(C['OUT'], 1)
        b.if_(C['F14'], escribe)
        b.sub(C['CNT'], 1)

    def repetir():
        _leer_buf(b, C, src, C['POS'], C['V'])
        b.add(C['POS'], 1)
        b.sub(C['REST'], 1)
        _copiar(b, C, C['CNT'], C['CUENTA'])
        b.while_(C['CNT'], lambda: repetir_uno())

    def repetir_uno():
        _hay_cupo(b, C, C['F14'])
        def escribe():
            _escribir_buf(b, C, dst, C['OUT'], C['V'])
            b.add(C['OUT'], 1)
        b.if_(C['F14'], escribe)
        b.sub(C['CNT'], 1)

    def cuerpo():
        _leer_buf(b, C, src, C['POS'], C['BYTE'])
        b.add(C['POS'], 1)
        b.sub(C['REST'], 1)
        _leer_arr(b, C, 'RLTIPO', C['BYTE'], C['CLASE'])
        _leer_arr(b, C, 'RLCUENTA', C['BYTE'], C['CUENTA'])
        _igual_const(b, C, C['CLASE'], 0, C['F0'])
        b.if_(C['F0'], literal)
        _igual_const(b, C, C['CLASE'], 1, C['F0'])
        b.if_(C['F0'], lambda: b.set(C['REST'], 0))
        _igual_const(b, C, C['CLASE'], 2, C['F0'])
        b.if_(C['F0'], repetir)

    b.while_(C['REST'], cuerpo)
    _guardar_longitud(b, C, out_len, C['OUT'])
    return C


def _a85_paso(b, C, dig):
    _copiar(b, C, C['CARRY'], dig)
    for nombre in ('B3', 'B2', 'B1', 'B0'):
        _leer_arr(b, C, 'DIV85', C[nombre], C['Q'])
        _leer_arr(b, C, 'MOD85', C[nombre], C['RES'])
        _sumar(b, C, C['RES'], C['CARRY'])
        _leer_arr(b, C, 'MAY256', C['RES'], C['F0'])
        b.if_(C['F0'], lambda: (b.sub(C['RES'], 256), b.add(C['Q'], 1)))
        _copiar(b, C, C[nombre], C['RES'])
        _copiar(b, C, C['CARRY'], C['Q'])


def _a85_emitir_byte(b, C, dst, celda):
    _escribir_buf(b, C, dst, C['OUT'], celda)
    b.add(C['OUT'], 1)


def _a85_emitir_cuatro(b, C, dst):
    for nombre in ('B0', 'B1', 'B2', 'B3'):
        _a85_emitir_byte(b, C, dst, C[nombre])


def emitir_ascii85(b, *, src, dst, src_len, out_len, work, cap=4096):
    """Añade a `b` el filtro ASCII85Decode; devuelve su `layout`."""
    _comprobar_bf(b)
    C = _disposicion_interna('ascii85', work, cap, {})
    _iniciar(b, C)
    _init_tablas(b, C, ['A85VAL', 'A85TIPO', 'DIV85', 'MOD85', 'MAY256'])
    _copiar(b, C, C['REST'], src_len)

    def reiniciar_grupo():
        _poner(b, C, C['CNT'], 0)
        for nombre in ('B0', 'B1', 'B2', 'B3'):
            b.clear(C[nombre])

    def cuerpo():
        _leer_buf(b, C, src, C['POS'], C['BYTE'])
        b.add(C['POS'], 1)
        b.sub(C['REST'], 1)
        _leer_arr(b, C, 'A85TIPO', C['BYTE'], C['TIPO'])
        _leer_arr(b, C, 'A85VAL', C['BYTE'], C['DIG'])

        def es_digito():
            _a85_paso(b, C, C['DIG'])
            b.add(C['CNT'], 1)
            _igual_const(b, C, C['CNT'], 5, C['F0'])

            def cerrar_grupo():
                _a85_emitir_cuatro(b, C, dst)
                reiniciar_grupo()

            b.if_(C['F0'], cerrar_grupo)

        def es_z():
            _es_cero(b, C, C['CNT'], C['F0'])

            def ceros():
                b.clear(C['Q'])
                for _ in range(4):
                    _a85_emitir_byte(b, C, dst, C['Q'])

            b.if_(C['F0'], ceros)

        def terminar():
            _poner(b, C, C['REST'], 0)

        _igual_const(b, C, C['TIPO'], 0, C['F1'])
        b.if_(C['F1'], es_digito)
        _igual_const(b, C, C['TIPO'], 2, C['F1'])
        b.if_(C['F1'], es_z)
        _igual_const(b, C, C['TIPO'], 3, C['F1'])
        b.if_(C['F1'], terminar)
        _igual_const(b, C, C['TIPO'], 4, C['F1'])
        b.if_(C['F1'], terminar)

    b.while_(C['REST'], cuerpo)

    _no_cero(b, C, C['CNT'], C['F0'])

    def parcial():
        _copiar(b, C, C['NPAR'], C['CNT'])
        _poner(b, C, C['K'], 5)
        _restar(b, C, C['K'], C['CNT'])

        def paso_relleno():
            _poner(b, C, C['DIG'], 84)
            _a85_paso(b, C, C['DIG'])
            b.add(C['CNT'], 1)
            b.sub(C['K'], 1)

        b.while_(C['K'], paso_relleno)

        def emitir_n(k):
            def cuerpo_n():
                for i in range(k):
                    _a85_emitir_byte(b, C, dst, C['B%d' % i])
            _igual_const(b, C, C['NPAR'], k + 1, C['F1'])
            b.if_(C['F1'], cuerpo_n)

        emitir_n(1)
        emitir_n(2)
        emitir_n(3)

    b.if_(C['F0'], parcial)
    _guardar_longitud(b, C, out_len, C['OUT'])
    return C


def _lzw_leer_codigo(b, C, src):
    _poner(b, C, C['CODE'], 0)
    _copiar(b, C, C['K'], C['WIDTH'])

    def bit():
        _es_cero(b, C, C['NBITS'], C['F0'])

        def cargar():
            _leer_buf(b, C, src, C['POS'], C['CURBYTE'])
            b.add(C['POS'], 1)
            b.sub(C['REST'], 1)
            _poner(b, C, C['NBITS'], 8)

        b.if_(C['F0'], cargar)
        _leer_arr(b, C, 'MSB', C['CURBYTE'], C['BIT'])
        _leer_arr(b, C, 'SHIFTL', C['CURBYTE'], C['TMPA'])
        _copiar(b, C, C['CURBYTE'], C['TMPA'])
        b.sub(C['NBITS'], 1)
        _copiar(b, C, C['TMPB'], C['CODE'])
        b.clear(C['CODE'])
        b.while_(C['TMPB'], lambda: (b.sub(C['TMPB'], 1), b.add(C['CODE'], 2)))
        b.move(C['BIT'], C['CODE'])
        b.sub(C['K'], 1)

    b.while_(C['K'], bit)


def _lzw_volcar(b, C, dst, codigo, cap=None):
    _copiar(b, C, C['TRAZA'], codigo)
    _poner(b, C, C['SP'], 0)
    _leer_arr(b, C, 'GE256', C['TRAZA'], C['ESPC'])

    def desenrollar():
        _leer_arr(b, C, 'SUF', C['TRAZA'], C['VAL'])
        _escribir_arr(b, C, 'PILA', C['SP'], C['VAL'])
        b.add(C['SP'], 1)
        _leer_arr(b, C, 'PRE', C['TRAZA'], C['TMPA'])
        _copiar(b, C, C['TRAZA'], C['TMPA'])
        _leer_arr(b, C, 'GE256', C['TRAZA'], C['ESPC'])

    b.while_(C['ESPC'], desenrollar)
    _copiar(b, C, C['FIRST'], C['TRAZA'])
    _escribir_arr(b, C, 'PILA', C['SP'], C['TRAZA'])
    b.add(C['SP'], 1)

    def sacar():
        b.sub(C['SP'], 1)
        _leer_arr(b, C, 'PILA', C['SP'], C['VAL'])
        if cap is not None:
            _hay_cupo(b, C, C['F14'])
        def escribe():
            _escribir_buf(b, C, dst, C['OUT'], C['VAL'])
            b.add(C['OUT'], 1)
        if cap is not None:
            b.if_(C['F14'], escribe)
        else:
            escribe()

    b.while_(C['SP'], sacar)


def emitir_lzw(b, *, src, dst, src_len, out_len, work, cap=4096,
               early_change=True, early_cell=None):
    """Añade a `b` el filtro LZWDecode; devuelve su `layout`.

    Si `early_cell` es una celda (0/1), EarlyChange se lee en ejecución
    (1 = early change, valor PDF por defecto); si no, se usa `early_change`.
    """
    _comprobar_bf(b)
    C = _disposicion_interna('lzw', work, cap, {})
    _iniciar(b, C)
    _init_tablas(b, C, ['MSB', 'SHIFTL', 'GE256'])
    _preparar_cupo(b, C, cap)
    _copiar(b, C, C['REST'], src_len)
    _poner(b, C, C['WIDTH'], 9)
    if early_cell is None:
        _poner(b, C, C['UMBRAL'], 511 if early_change else 512)
    else:
        _poner(b, C, C['UMBRAL'], 512)
        _restar(b, C, C['UMBRAL'], early_cell)
    _poner(b, C, C['NEXT'], 258)
    _poner(b, C, C['SEGUIR'], 1)

    def reiniciar():
        _poner(b, C, C['NEXT'], 258)
        _poner(b, C, C['WIDTH'], 9)
        if early_cell is None:
            _poner(b, C, C['UMBRAL'], 511 if early_change else 512)
        else:
            _poner(b, C, C['UMBRAL'], 512)
            _restar(b, C, C['UMBRAL'], early_cell)
        _poner(b, C, C['PREV_VALID'], 0)

    def primero():
        _escribir_buf(b, C, dst, C['OUT'], C['CODE'])
        b.add(C['OUT'], 1)
        _copiar(b, C, C['PREV'], C['CODE'])
        _copiar(b, C, C['PREV_FIRST'], C['CODE'])
        _poner(b, C, C['PREV_VALID'], 1)

    def especial():
        _lzw_volcar(b, C, dst, C['PREV'], cap)
        _escribir_buf(b, C, dst, C['OUT'], C['PREV_FIRST'])
        b.add(C['OUT'], 1)
        _escribir_arr(b, C, 'PRE', C['NEXT'], C['PREV'])
        _escribir_arr(b, C, 'SUF', C['NEXT'], C['PREV_FIRST'])

    def normal():
        _lzw_volcar(b, C, dst, C['CODE'], cap)
        _escribir_arr(b, C, 'PRE', C['NEXT'], C['PREV'])
        _escribir_arr(b, C, 'SUF', C['NEXT'], C['FIRST'])
        _copiar(b, C, C['PREV_FIRST'], C['FIRST'])

    def tras_anadir():
        _copiar(b, C, C['PREV'], C['CODE'])
        b.add(C['NEXT'], 1)
        _igual_const(b, C, C['WIDTH'], 12, C['F2'])
        _es_cero(b, C, C['F2'], C['F3'])
        b.if_(C['F2'], lambda: None)

        def quizas():
            _igual_celda(b, C, C['NEXT'], C['UMBRAL'], C['F0'])

            def subir():
                b.add(C['WIDTH'], 1)
                _igual_const(b, C, C['WIDTH'], 10, C['F4'])
                _igual_const(b, C, C['WIDTH'], 11, C['F5'])

                def diez():
                    if early_cell is None:
                        _poner(b, C, C['UMBRAL'],
                               (1023 if early_change else 1024))
                    else:
                        _poner(b, C, C['UMBRAL'], 1024)
                        _restar(b, C, C['UMBRAL'], early_cell)

                def once():
                    if early_cell is None:
                        _poner(b, C, C['UMBRAL'],
                               (2047 if early_change else 2048))
                    else:
                        _poner(b, C, C['UMBRAL'], 2048)
                        _restar(b, C, C['UMBRAL'], early_cell)

                _poner(b, C, C['UMBRAL'], 0)
                b.if_(C['F4'], diez)
                b.if_(C['F5'], once)

            b.if_(C['F0'], subir)

        b.if_(C['F3'], quizas)

    def continuar():
        _igual_celda(b, C, C['CODE'], C['NEXT'], C['F0'])
        _es_cero(b, C, C['F0'], C['F1'])
        b.if_(C['F0'], especial)
        b.if_(C['F1'], normal)
        tras_anadir()

    def datos():
        _es_cero(b, C, C['PREV_VALID'], C['F0'])
        _no_cero(b, C, C['PREV_VALID'], C['F1'])
        b.if_(C['F0'], primero)
        b.if_(C['F1'], continuar)

    def cuerpo():
        _lzw_leer_codigo(b, C, src)
        _poner(b, C, C['ESDATO'], 1)
        _igual_const(b, C, C['CODE'], 256, C['F0'])

        def borrar():
            _poner(b, C, C['ESDATO'], 0)
            reiniciar()

        b.if_(C['F0'], borrar)
        _igual_const(b, C, C['CODE'], 257, C['F0'])

        def eod():
            _poner(b, C, C['ESDATO'], 0)
            _poner(b, C, C['SEGUIR'], 0)

        b.if_(C['F0'], eod)
        b.if_(C['ESDATO'], datos)

    b.while_(C['SEGUIR'], cuerpo)
    _guardar_longitud(b, C, out_len, C['OUT'])
    return C


def _y_logico(b, C, a, d, out):
    _copiar(b, C, C['S5'], a)
    b.clear(out)
    b.if_(C['S5'], lambda: _copiar(b, C, out, d))


def _menor_igual(b, C, x, y, out):
    _leer_arr(b, C, 'NEG510', y, C['TMPB'])
    _copiar(b, C, C['TMPC'], x)
    _sumar(b, C, C['TMPC'], C['TMPB'])
    _leer_arr(b, C, 'LE510', C['TMPC'], out)


def _pred_formula(b, C, tipo):
    if tipo == 0:
        _poner(b, C, C['PRED'], 0)
    elif tipo == 1:
        _copiar(b, C, C['PRED'], C['VA'])
    elif tipo == 2:
        _copiar(b, C, C['PRED'], C['VB'])
    elif tipo == 3:
        _copiar(b, C, C['S'], C['VA'])
        _sumar(b, C, C['S'], C['VB'])
        _leer_arr(b, C, 'MITAD', C['S'], C['PRED'])
    else:
        _leer_arr(b, C, 'NEG255', C['VC'], C['TMPA'])
        _copiar(b, C, C['I1'], C['VA'])
        _sumar(b, C, C['I1'], C['TMPA'])
        _copiar(b, C, C['I2'], C['VB'])
        _sumar(b, C, C['I2'], C['TMPA'])
        _leer_arr(b, C, 'ABS', C['I2'], C['PA'])
        _leer_arr(b, C, 'ABS', C['I1'], C['PB'])
        _copiar(b, C, C['S'], C['I1'])
        _sumar(b, C, C['S'], C['I2'])
        _leer_arr(b, C, 'PC', C['S'], C['PC'])
        _menor_igual(b, C, C['PA'], C['PB'], C['F4'])
        _menor_igual(b, C, C['PA'], C['PC'], C['F5'])
        _menor_igual(b, C, C['PB'], C['PC'], C['F6'])
        _y_logico(b, C, C['F4'], C['F5'], C['F7'])
        _es_cero(b, C, C['F7'], C['F0'])
        _y_logico(b, C, C['F0'], C['F6'], C['F1'])
        _copiar(b, C, C['PRED'], C['VC'])
        b.if_(C['F7'], lambda: _copiar(b, C, C['PRED'], C['VA']))
        b.if_(C['F1'], lambda: _copiar(b, C, C['PRED'], C['VB']))


def _pred_calcular(b, C, predictor):
    if predictor != 15:
        tipo = {2: 1, 10: 0, 11: 1, 12: 2, 13: 3, 14: 4}[predictor]
        _pred_formula(b, C, tipo)
        return
    _poner(b, C, C['PRED'], 0)
    for k in range(5):
        _igual_const(b, C, C['FILTRO'], k, C['F10'])

        def cuerpo(k=k):
            _pred_formula(b, C, k)

        b.if_(C['F10'], cuerpo)


def _pred_cuerpo_byte(b, C, src, dst, predictor, needs_izq, needs_arriba):
    _leer_buf(b, C, src, C['INPOS'], C['RAW'])
    b.add(C['INPOS'], 1)
    b.sub(C['REST'], 1)
    if needs_izq:
        b.clear(C['VA'])
        if needs_arriba:
            b.clear(C['VC'])
    if needs_arriba:
        b.clear(C['VB'])
    if needs_izq:
        _no_cero(b, C, C['NSIN'], C['F0'])
        _es_cero(b, C, C['NSIN'], C['F1'])

        def sin_izq():
            b.sub(C['NSIN'], 1)

        def con_izq():
            _leer_buf(b, C, dst, C['IZQ'], C['VA'])
            b.add(C['IZQ'], 1)
            if needs_arriba:
                _no_cero(b, C, C['HAYUP'], C['F2'])

                def upleft():
                    _leer_buf(b, C, dst, C['ARRIZ'], C['VC'])
                    b.add(C['ARRIZ'], 1)

                b.if_(C['F2'], upleft)

        b.if_(C['F0'], sin_izq)
        b.if_(C['F1'], con_izq)
    if needs_arriba:
        _no_cero(b, C, C['HAYUP'], C['F3'])

        def leer_up():
            _leer_buf(b, C, dst, C['ARR'], C['VB'])
            b.add(C['ARR'], 1)

        b.if_(C['F3'], leer_up)
    _pred_calcular(b, C, predictor)
    _sumar(b, C, C['RAW'], C['PRED'])
    _leer_arr(b, C, 'MOD256', C['RAW'], C['RECON'])
    _escribir_buf(b, C, dst, C['OUT'], C['RECON'])
    b.add(C['OUT'], 1)
    b.sub(C['CNT'], 1)


def _pred_aplicar_runtime(b, C):
    """Aplica la fórmula de la fila según C['TIPO'] (0..4) o tag (15)."""
    _poner(b, C, C['PRED'], 0)
    for k in range(5):
        _igual_const(b, C, C['TIPO'], k, C['F10'])

        def cuerpo(k=k):
            _pred_formula(b, C, k)

        b.if_(C['F10'], cuerpo)

    def tag():
        _poner(b, C, C['PRED'], 0)
        for k in range(5):
            _igual_const(b, C, C['FILTRO'], k, C['F10'])

            def cuerpo(k=k):
                _pred_formula(b, C, k)

            b.if_(C['F10'], cuerpo)

    _igual_const(b, C, C['TIPO'], 15, C['F11'])
    b.if_(C['F11'], tag)


def _pred_corta(b, C):
    """Sin más entrada, la fila acaba aquí aunque esté incompleta."""
    _es_cero(b, C, C['REST'], C['F0'])
    b.if_(C['F0'], lambda: b.clear(C['CNT']))


def emitir_predictor(b, *, predictor, colors=1, columns=1, bits=8,
                     src, dst, src_len, out_len, work, cap=4096,
                     predictor_cell=None, colors_cell=None,
                     columns_cell=None):
    """Añade a `b` el filtro de predicción TIFF o PNG; devuelve su `layout`.

    En PNG (predictor 10..15) cada fila de entrada empieza por su byte de
    tipo 0..4, que se consume sin escribirse a la salida.  En 10..14 el
    filtro aplicado es el fijo `predictor-10`; en 15 se usa el byte.

    Con `predictor_cell`, `colors_cell` y `columns_cell` (celdas planas,
    valores 0..2^64) se emite un único predictor universal que lee
    /Predictor (2 o 10..15), /Colors y /Columns en ejecución; /Predictor 2
    es TIFF horizontal y 10..15 PNG con byte de tipo por fila.
    """
    _comprobar_bf(b)
    runtime = predictor_cell is not None
    params = {'predictor': predictor, 'colors': colors, 'columns': columns,
              'bits': bits}
    C = _disposicion_interna('predictor', work, cap, params)
    _iniciar(b, C)
    if runtime:
        assert colors_cell is not None and columns_cell is not None
        tablas = ['MOD256', 'MITAD', 'NEG255', 'ABS', 'NEG510', 'LE510',
                  'PC']
        _init_tablas(b, C, tablas)
        _copiar(b, C, C['REST'], src_len)
        # TIPO = predictor-10 (10..14), 15 (leer tag) o 1 (TIFF predictor 2)
        # PNGF = 1 si predictor >= 10 (consume byte de tipo por fila)
        _poner(b, C, C['TIPO'], 0)
        _poner(b, C, C['PNGF'], 0)
        _poner(b, C, C['F12'], 2)
        _igual_celda(b, C, predictor_cell, C['F12'], C['F13'])
        b.if_(C['F13'], lambda: _poner(b, C, C['TIPO'], 1))
        for v in range(10, 16):
            _poner(b, C, C['F12'], v)
            _igual_celda(b, C, predictor_cell, C['F12'], C['F13'])
            def marca(v=v):
                _poner(b, C, C['PNGF'], 1)
                if v == 15:
                    _poner(b, C, C['TIPO'], 15)
                else:
                    _poner(b, C, C['TIPO'], v - 10)
            b.if_(C['F13'], marca)
        # rowbytes = colors * columns en C['FL']
        _poner(b, C, C['FL'], 0)
        _copiar(b, C, C['CNTA'], colors_cell)
        def mul_paso():
            _sumar(b, C, C['FL'], columns_cell)
            b.sub(C['CNTA'], 1)
        b.while_(C['CNTA'], mul_paso)
        _poner(b, C, C['HAYUP'], 0)

        def fila_rt():
            def lee_tag():
                _leer_buf(b, C, src, C['INPOS'], C['FILTRO'])
                b.add(C['INPOS'], 1)
                b.sub(C['REST'], 1)
            _no_cero(b, C, C['PNGF'], C['F0'])
            b.if_(C['F0'], lee_tag)
            _copiar(b, C, C['FILA'], C['OUT'])
            _copiar(b, C, C['IZQ'], C['FILA'])
            _copiar(b, C, C['NSIN'], colors_cell)
            _copiar(b, C, C['ARR'], C['FILA_PREV'])
            _copiar(b, C, C['ARRIZ'], C['FILA_PREV'])
            _copiar(b, C, C['CNT'], C['FL'])

            def un_byte_rt():
                _leer_buf(b, C, src, C['INPOS'], C['RAW'])
                b.add(C['INPOS'], 1)
                b.sub(C['REST'], 1)
                b.clear(C['VA'])
                b.clear(C['VC'])
                b.clear(C['VB'])
                _no_cero(b, C, C['NSIN'], C['F0'])
                _es_cero(b, C, C['NSIN'], C['F1'])
                def sin_izq():
                    b.sub(C['NSIN'], 1)
                def con_izq():
                    _leer_buf(b, C, dst, C['IZQ'], C['VA'])
                    b.add(C['IZQ'], 1)
                    _no_cero(b, C, C['HAYUP'], C['F2'])
                    def upleft():
                        _leer_buf(b, C, dst, C['ARRIZ'], C['VC'])
                        b.add(C['ARRIZ'], 1)
                    b.if_(C['F2'], upleft)
                b.if_(C['F0'], sin_izq)
                b.if_(C['F1'], con_izq)
                _no_cero(b, C, C['HAYUP'], C['F3'])
                def leer_up():
                    _leer_buf(b, C, dst, C['ARR'], C['VB'])
                    b.add(C['ARR'], 1)
                b.if_(C['F3'], leer_up)
                _pred_aplicar_runtime(b, C)
                _sumar(b, C, C['RAW'], C['PRED'])
                _leer_arr(b, C, 'MOD256', C['RAW'], C['RECON'])
                _escribir_buf(b, C, dst, C['OUT'], C['RECON'])
                b.add(C['OUT'], 1)
                b.sub(C['CNT'], 1)
                _pred_corta(b, C)
            _pred_corta(b, C)
            b.while_(C['CNT'], un_byte_rt)
            _poner(b, C, C['HAYUP'], 1)
            _copiar(b, C, C['FILA_PREV'], C['FILA'])
        b.while_(C['REST'], fila_rt)
        _guardar_longitud(b, C, out_len, C['OUT'])
        return C

    tablas = ['MOD256']
    if predictor in (13, 15):
        tablas.append('MITAD')
    if predictor in (14, 15):
        tablas.extend(['NEG255', 'ABS', 'NEG510', 'LE510', 'PC'])
    _init_tablas(b, C, tablas)
    _copiar(b, C, C['REST'], src_len)
    rowbytes = colors * columns
    needs_izq = predictor in (2, 11, 13, 14, 15)
    needs_arriba = predictor in (12, 13, 14, 15)
    es_png = predictor >= 10
    _poner(b, C, C['HAYUP'], 0)

    def fila():
        if es_png:
            _leer_buf(b, C, src, C['INPOS'], C['FILTRO'])
            b.add(C['INPOS'], 1)
            b.sub(C['REST'], 1)
        if needs_izq or needs_arriba:
            _copiar(b, C, C['FILA'], C['OUT'])
        if needs_izq:
            _copiar(b, C, C['IZQ'], C['FILA'])
            _poner(b, C, C['NSIN'], colors)
        if needs_arriba:
            _copiar(b, C, C['ARR'], C['FILA_PREV'])
            if needs_izq:
                _copiar(b, C, C['ARRIZ'], C['FILA_PREV'])
        _poner(b, C, C['CNT'], rowbytes)

        def un_byte():
            _pred_cuerpo_byte(b, C, src, dst, predictor, needs_izq,
                              needs_arriba)
            _pred_corta(b, C)

        _pred_corta(b, C)
        b.while_(C['CNT'], un_byte)
        if needs_arriba:
            _poner(b, C, C['HAYUP'], 1)
            _copiar(b, C, C['FILA_PREV'], C['FILA'])

    b.while_(C['REST'], fila)
    _guardar_longitud(b, C, out_len, C['OUT'])
    return C


# ===========================================================================
# Decodificadores Python de referencia (misma semántica que los emisores BF)
# ===========================================================================
# Los emisores de arriba son la implementación Brainfuck; estas funciones
# reproducen su contrato byte a byte en Python para el camino de análisis
# (pdfparse.ResolvedorRecursos, lector._datos_stream y pruebas).  Se usan
# también como oráculo de los emisores BF y para decodificar /Contents y
# streams cuando no se emite código BF.  Cualquier cambio de semántica debe
# hacerse en los dos lados.

class ErrorFiltro(ValueError):
    """Filtro de stream PDF inválido o no soportado en el camino Python."""


_ESPACIOS_PDF = b'\x00\t\n\x0c\r '
_HEX_DIGITOS = b'0123456789abcdefABCDEF'


def decodificar_asciihex(datos):
    """ASCIIHexDecode: pares hex; termina en `>`; nibble impar a 0."""
    datos = bytes(datos)
    nibbles = []
    for c in datos:
        if c in _ESPACIOS_PDF:
            continue
        if c == 0x3E:  # '>'
            break
        if c not in _HEX_DIGITOS:
            break
        nibbles.append(c)
    if len(nibbles) % 2:
        nibbles.append(0x30)
    salida = bytearray(len(nibbles) // 2)
    for i in range(0, len(nibbles), 2):
        salida[i // 2] = int(bytes(nibbles[i:i + 2]), 16)
    return bytes(salida)


def decodificar_ascii85(datos, max_salida=32 * 1024 * 1024):
    """ASCII85Decode: grupos de 5 dígitos `!`..`u`, `z`, fin `~>`.

    Coincide con emitir_ascii85: grupos parciales se completan con `u` y
    producen n-1 bytes; el valor del grupo se reduce módulo 2^32.
    `max_salida` acota la expansión (presupuesto; lanza ErrorFiltro).
    """
    datos = bytes(datos)
    salida = bytearray()
    grupo = []
    i = 0
    n = len(datos)
    terminado = False

    def vuelca(grupo, ndig):
        valor = 0
        for d in grupo:
            valor = (valor * 85 + d) & 0xFFFFFFFF
        if ndig == 5:
            salida.extend(((valor >> 24) & 0xFF, (valor >> 16) & 0xFF,
                           (valor >> 8) & 0xFF, valor & 0xFF))
        else:
            for k in range(ndig - 1):
                salida.append((valor >> (24 - 8 * k)) & 0xFF)

    while i < n and not terminado:
        c = datos[i]
        i += 1
        if c in _ESPACIOS_PDF:
            continue
        if c == 0x7E:  # '~'
            if i < n and datos[i] == 0x3E:
                i += 1
            terminado = True
            break
        if c == 0x7A and not grupo:  # 'z' en frontera
            salida.extend(b'\x00\x00\x00\x00')
            if max_salida is not None and len(salida) > max_salida:
                raise ErrorFiltro('ASCII85: salida excesiva')
            continue
        if 0x21 <= c <= 0x75:  # '!'..'u'
            grupo.append(c - 33)
            if len(grupo) == 5:
                vuelca(grupo, 5)
                grupo = []
                if max_salida is not None and len(salida) > max_salida:
                    raise ErrorFiltro('ASCII85: salida excesiva')
            continue
        # Carácter ajeno: se ignora de forma tolerante (entradas corruptas).
    if grupo:
        ndig = len(grupo)
        while len(grupo) < 5:
            grupo.append(84)
        vuelca(grupo, ndig)
    return bytes(salida)


def decodificar_runlength(datos, max_salida=32 * 1024 * 1024):
    """RunLengthDecode: 0..127 literales, 129..255 repeticiones, 128 fin."""
    datos = bytes(datos)
    salida = bytearray()
    i = 0
    n = len(datos)
    while i < n:
        L = datos[i]
        i += 1
        if L == 128:
            break
        if L <= 127:
            fin = min(n, i + L + 1)
            salida.extend(datos[i:fin])
            i = fin
        else:
            if i >= n:
                break
            salida.extend(datos[i:i + 1] * (257 - L))
            i += 1
        if max_salida is not None and len(salida) > max_salida:
            raise ErrorFiltro('RunLength: salida excesiva')
    return bytes(salida)


def decodificar_lzw(datos, early_change=True, max_salida=None):
    """LZWDecode (PDF, MSB-first, 9..12 bits, Clear 256, EOD 257).

    `early_change` (DecodeParms /EarlyChange, por defecto 1) adelanta un
    código el cambio de ancho, igual que `emitir_lzw(early_change=True)`.
    """
    datos = bytes(datos)
    if max_salida is None:
        max_salida = 32 * 1024 * 1024
    early = 1 if early_change else 0
    n = len(datos)
    pos_bits = 0
    total_bits = n * 8

    def leer(ancho):
        nonlocal pos_bits
        if pos_bits + ancho > total_bits:
            return None
        valor = 0
        for _ in range(ancho):
            byte = datos[pos_bits >> 3]
            bit = (byte >> (7 - (pos_bits & 7))) & 1
            valor = (valor << 1) | bit
            pos_bits += 1
        return valor

    def tabla_nueva():
        return [bytes([i]) for i in range(256)] + [b'', b'']

    tabla = tabla_nueva()
    ancho = 9
    siguiente = 258
    prev = None
    salida = bytearray()

    def reinit():
        nonlocal tabla, ancho, siguiente, prev
        tabla = tabla_nueva()
        ancho = 9
        siguiente = 258
        prev = None

    while True:
        if pos_bits >= total_bits:
            break
        codigo = leer(ancho)
        if codigo is None:
            break
        if codigo == 257:  # EOD
            break
        if codigo == 256:  # Clear
            reinit()
            continue
        if prev is None:
            if codigo >= len(tabla) or codigo < 256:
                if codigo < 256:
                    nxt = bytes([codigo])
                else:
                    break
            else:
                nxt = tabla[codigo]
            salida.extend(nxt)
            prev = nxt
            continue
        if codigo < len(tabla):
            entrada = tabla[codigo]
        elif codigo == siguiente:
            entrada = prev + prev[:1]
        else:
            raise ErrorFiltro('LZW: código %d fuera de tabla (%d)' %
                              (codigo, siguiente))
        salida.extend(entrada)
        if siguiente < 4096:
            tabla.append(prev + entrada[:1])
            siguiente += 1
            # Mismo umbral que el codificador de test_filtros.py y
            # emitir_lzw: con early_change el ancho sube al llegar a
            # 512/1024/2048; sin él, a 513/1025/2049.
            umbral = ((1 << ancho) + (0 if early else 1))
            if ancho < 12 and siguiente == umbral:
                ancho += 1
        prev = entrada
        if max_salida is not None and len(salida) > max_salida:
            raise ErrorFiltro('LZW: salida excesiva')
    return bytes(salida)


def aplicar_predictor(datos, predictor=1, colors=1, columns=1, bits=8):
    """Predictor TIFF (2) o PNG (10..15) sobre filas de `columns` muestras.

    `predictor` 1 es identidad. En PNG (10..15) cada fila lleva delante su
    byte de tipo de filtro 0..4, como en PNG/PDF reales: `10..14` consume
    el byte y aplica el filtro fijo
    Predictor-10; `15` obedece el byte de cada fila. `bits` debe ser 8 en
    TIFF predictor; PNG usa bpp = ceil(colors*bits/8). OJO: el emisor BF
    histórico `emitir_predictor` de este módulo no antepone el byte en
    10..14 (su prueba `filtrar_pred` genera sin byte); el decodificador
    Python sigue ISO 32000/PNG, no ese contrato antiguo.
    """
    datos = bytes(datos)
    predictor = int(predictor or 1)
    colors = int(colors or 1)
    columns = int(columns or 1)
    bits = int(bits or 8)
    if predictor == 1:
        return datos
    if predictor == 0:
        return datos
    if colors <= 0 or columns <= 0 or bits not in (1, 2, 4, 8, 16):
        raise NotImplementedError('predictor con parámetros no válidos')
    if predictor == 2:
        if bits != 8:
            raise NotImplementedError('predictor TIFF solo admite bits=8')
        bpp = colors
        rowbytes = colors * columns
        if rowbytes <= 0:
            return datos
        salida = bytearray()
        prev = bytearray(rowbytes)
        n = len(datos)
        for off in range(0, n, rowbytes):
            fila = bytearray(datos[off:off + rowbytes])
            if len(fila) < rowbytes:
                fila.extend(b'\x00' * (rowbytes - len(fila)))
            for j in range(rowbytes):
                izq = fila[j - bpp] if j >= bpp else 0
                fila[j] = (fila[j] + izq) & 255
            salida.extend(fila)
            prev = fila
        return bytes(salida)
    if 10 <= predictor <= 15:
        rowbytes = (colors * columns * bits + 7) // 8
        bpp = max(1, (colors * bits + 7) // 8)
        if rowbytes <= 0:
            return datos
        salida = bytearray()
        prev = bytearray(rowbytes)
        i = 0
        n = len(datos)
        while i < n:
            # En PNG (predictores 10..15) cada fila lleva delante un byte de
            # tipo de filtro 0..4.  Para 10..14 se usa el filtro fijo que
            # indica /Predictor; para 15 se obedece el byte de cada fila.
            if i >= n:
                break
            tag = datos[i]
            i += 1
            if predictor == 15:
                f = tag if 0 <= tag <= 4 else 0
            else:
                f = predictor - 10
            crudo = datos[i:i + rowbytes]
            i += rowbytes
            if len(crudo) < rowbytes:
                crudo = crudo + b'\x00' * (rowbytes - len(crudo))
            fila = bytearray(rowbytes)
            for j in range(rowbytes):
                raw = crudo[j]
                a = fila[j - bpp] if j >= bpp else 0
                b = prev[j]
                c = prev[j - bpp] if j >= bpp else 0
                if f == 0:
                    p = 0
                elif f == 1:
                    p = a
                elif f == 2:
                    p = b
                elif f == 3:
                    p = (a + b) // 2
                elif f == 4:
                    pa = abs(b - c)
                    pb = abs(a - c)
                    pc = abs(a + b - 2 * c)
                    if pa <= pb and pa <= pc:
                        p = a
                    elif pb <= pc:
                        p = b
                    else:
                        p = c
                else:
                    p = 0
                fila[j] = (raw + p) & 255
            salida.extend(fila)
            prev = fila
        return bytes(salida)
    raise NotImplementedError('predictor %r no soportado' % predictor)


_NOMBRES_FILTRO = {
    'FlateDecode': 'FlateDecode', 'Fl': 'FlateDecode',
    'LZWDecode': 'LZWDecode', 'LZW': 'LZWDecode',
    'ASCII85Decode': 'ASCII85Decode', 'A85': 'ASCII85Decode',
    'ASCIIHexDecode': 'ASCIIHexDecode', 'AHx': 'ASCIIHexDecode',
    'RunLengthDecode': 'RunLengthDecode', 'RL': 'RunLengthDecode',
    # Conectores Python de imagen (no tienen emisor BF en este módulo)
    'JPXDecode': 'JPXDecode', 'JPX': 'JPXDecode',
    'JBIG2Decode': 'JBIG2Decode',
}


def decodificar_filtro(datos, filtro, params=None, max_salida=None,
                       max_entrada=None):
    """Decodifica UN filtro (nombre PDF) y aplica su predictor si lo lleva."""
    if isinstance(params, dict):
        params = {(k[1:] if isinstance(k, str) and k.startswith('/') else k): v
                  for k, v in params.items()}
    else:
        params = {}
    nombre = _NOMBRES_FILTRO.get(str(filtro), str(filtro))
    if nombre == 'FlateDecode':
        try:
            import tarjetas as _tarj
            datos = _tarj.inflar_limitado(bytes(datos),
                                          max_salida=max_salida,
                                          limite_entrada=max_entrada)
        except ValueError as exc:
            raise ErrorFiltro('FlateDecode excede el cupo: %s' % exc)
        except Exception:
            try:
                import zlib as _z
                try:
                    datos = _z.decompress(bytes(datos))
                except _z.error:
                    datos = _z.decompress(bytes(datos), -15)
            except Exception as exc:
                raise ErrorFiltro('FlateDecode inválido: %s' % exc)
        datos = aplicar_predictor(
            datos, params.get('Predictor', 1), params.get('Colors', 1),
            params.get('Columns', 1), params.get('BitsPerComponent', 8))
        return datos
    if nombre == 'LZWDecode':
        ec = params.get('EarlyChange', 1)
        datos = decodificar_lzw(datos, early_change=bool(int(ec)) if ec is not None else True)
        return aplicar_predictor(
            datos, params.get('Predictor', 1), params.get('Colors', 1),
            params.get('Columns', 1), params.get('BitsPerComponent', 8))
    if nombre == 'ASCII85Decode':
        return decodificar_ascii85(datos)
    if nombre == 'ASCIIHexDecode':
        return decodificar_asciihex(datos)
    if nombre == 'RunLengthDecode':
        return decodificar_runlength(datos)
    if nombre == 'JPXDecode':
        try:
            import jpx as _jpx
        except Exception as exc:
            raise ErrorFiltro('JPXDecode: no se pudo importar jpx: %s' % exc)
        return _jpx.decodificar_jpx(bytes(datos), decode_parms=params).datos
    if nombre == 'JBIG2Decode':
        try:
            import jbig2 as _jbig2
        except Exception as exc:
            raise ErrorFiltro('JBIG2Decode: no se pudo importar jbig2: %s' % exc)
        return _jbig2.decodificar_jbig2(bytes(datos), decode_parms=params).datos
    if nombre in ('DCTDecode', 'DCT'):
        try:
            import jpeg as _jpeg
        except Exception as exc:
            raise ErrorFiltro('DCTDecode: no se pudo importar jpeg: %s' % exc)
        try:
            try:
                out = _jpeg.decodificar_dct(
                    bytes(datos), decode_parms=params, salida='muestras')
            except TypeError:
                out = _jpeg.decodificar_dct(bytes(datos), decode_parms=params)
        except Exception as exc:
            raise ErrorFiltro('DCTDecode inválido: %s' % exc)
        if hasattr(out, 'pixeles'):
            return bytes(out.pixeles)
        if hasattr(out, 'datos'):
            return bytes(out.datos)
        return bytes(out)
    if nombre in ('CCITTFaxDecode', 'CCF'):
        raise ErrorFiltro('CCITTFaxDecode solo está en Brainfuck (ccitt.py)')
    raise ErrorFiltro('filtro no soportado: %s' % nombre)


def decodificar_cadena(datos, cadena_filtros, decode_parms=None,
                       max_salida=None, max_entrada=None):
    """Aplica la cadena `/Filter` completa (nombre o array) con `/DecodeParms`.

    `decode_parms` puede ser None, un dict (un filtro) o un array paralelo de
    dicts/None.  También acepta claves con prefijo `/`.
    """
    def limpiar(d):
        if not isinstance(d, dict):
            return {}
        return {(k[1:] if isinstance(k, str) and k.startswith('/') else k): v
                for k, v in d.items()}

    filtros = cadena_filtros
    if filtros is None:
        return bytes(datos)
    if isinstance(filtros, (str, bytes)):
        filtros = [filtros]
    else:
        filtros = list(filtros)
    if not filtros:
        return bytes(datos)
    if isinstance(decode_parms, dict):
        parms = [limpiar(decode_parms)] * len(filtros)
    elif isinstance(decode_parms, (list, tuple)):
        parms = [limpiar(p) for p in decode_parms]
        while len(parms) < len(filtros):
            parms.append({})
    else:
        parms = [{} for _ in filtros]
    datos = bytes(datos)
    for i, filtro in enumerate(filtros):
        if isinstance(filtro, bytes):
            filtro = filtro.decode('latin-1')
        if isinstance(filtro, str) and filtro.startswith('/'):
            filtro = filtro[1:]
        if filtro is None:
            continue
        datos = decodificar_filtro(datos, filtro,
                                   parms[i] if i < len(parms) else {},
                                   max_salida=max_salida,
                                   max_entrada=max_entrada)
    return datos


# ---------------------------------------------------------------------------
# Puentes JPXDecode (jpx.py) con el emisor BF real
# ---------------------------------------------------------------------------

def parametros_jpx_pdf(datos=None, **kw):
    """Envuelve `jpx.parametros_jpx_pdf` (solo cabeceras, sin decodificar)."""
    import jpx as _jpx
    return _jpx.parametros_jpx_pdf(datos, **kw)


def disposicion_jpx_bf(*args, **kw):
    """Envuelve `jpx.disposicion_jpx_bf`."""
    import jpx as _jpx
    return _jpx.disposicion_jpx_bf(*args, **kw)


def emitir_jpx_bf(b, *, parametros=None, **kw):
    """Emite el decodificador JPX BF real (`jpx.emitir_jpx_bf`).

    `parametros` puede ser el dict de `parametros_jpx_pdf(datos)`; los
    argumentos de palabra clave se pasan tal cual a `jpx.emitir_jpx_bf`.
    """
    import jpx as _jpx
    if parametros:
        p = dict(parametros)
        p.update(kw)
        kw = p
    return _jpx.emitir_jpx_bf(b, **kw)


def emitir_jpxdecode_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
                        parametros, err=None):
    """Puente `/Filter /JPXDecode` -> `jpx.emitir_jpxdecode_bf`."""
    import jpx as _jpx
    return _jpx.emitir_jpxdecode_bf(
        b, src=src, src_len=src_len, dst=dst, out_len=out_len, work=work,
        cap=cap, parametros=parametros, err=err)
