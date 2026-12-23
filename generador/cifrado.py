"""Cifrado estándar de PDF (ISO 32000-1 §7.6.3 / ISO 32000-2 §7.6.4).

Solo librería estándar.  Implementa el security handler `/Filter /Standard`
con revisiones R 2..6:

  - V 1/2/4, R 2..4: clave derivada con MD5 (algoritmos 2, 3, 4 y 5),
    descifrado RC4 de 40..128 bits o AES-128 (CFM `/V2`, `/AESV2`) por
    objeto (`clave_objeto`, algoritmo 1).
  - V 5, R 5/6: AES-256 (`/AESV3`), `/O`/`/U` de 48 bytes, `/OE`/`/UE` de
    32 bytes y `/Perms`; algoritmo 2.B (SHA-256/384/512 + AES-128-CBC en
    bucle) para R 6 y SHA-256 directo para R 5.
  - Filtros de criptografía `/CF`, `/StmF` y `/StrF` (incluido `/Identity`),
    `/Length`, `/P`, `/EncryptMetadata` y `/ID[0]` del trailer.
  - Autenticación de contraseña de usuario y de propietario; permisos `/P`
    (imprimir, modificar, copiar, anotar, rellenar, accesibilidad, ensamblar,
    imprimir en alta calidad).
  - Descifrado y cifrado (para pruebas/emisión) de cadenas y streams con
    RC4 y AES-CBC con relleno PKCS#7; AES se implementa en Python puro
    (tablas T para cifrar, que es el camino caliente de R 6; descifrado por
    bytes para claridad) sin depender de pycryptodome/cryptography.

API principal:

    cif = CifradoEstandar.desde_diccionario(dic_encrypt, id0=id0,
                                             contrasena=b'')
    cif.autenticado                     # True si la contraseña es válida
    cif.tipo_autenticacion              # 'usuario' | 'propietario' | None
    cif.metodo_cadenas / cif.metodo_streams
    cif.descifrar_cadena(datos, num, gen)
    cif.descifrar_stream(datos, num, gen, es_metadata=False)
    cif.cifrar_cadena(datos, num, gen)       # para emisión/pruebas
    cif.cifrar_stream(datos, num, gen)
    cif.puede('imprimir') / cif.permisos_dict()

    cif, dic = CifradoEstandar.crear(r=4, contrasena_usuario='',
                                     contrasena_propietario='',
                                     id0=b'0123456789abcdef', p=-4)
    # `dic` es el diccionario /Encrypt listo para escribir en el PDF y
    # `cif` ya tiene la clave de fichero para cifrar cadenas/streams.

Primitivas exportadas: `rc4`, `aes_cbc_cifrar`, `aes_cbc_descifrar`,
`aes_cbc_cifrar_pdf`, `aes_cbc_descifrar_pdf`, `clave_objeto`,
`procesar_contrasena_r2_4`, `clave_usuario_r2_4`,
`clave_propietario_r2_4`, `calcular_u_r2_4`, `calcular_o_r2_4`,
`hash_r6`, `permisos_dict`, `METODOS`, `CIFRADO_NO_SOPORTADO`.

Fallback limpio: los errores de estructura o de revisiones no soportadas
lanzan `CifradoNoSoportado` (subclase de `ErrorCifrado`); una contraseña
incorrecta hace que `autenticar()` devuelva `None` y `autenticado` quede a
False, sin lanzar.  `pdf_extra.DocumentoPDF` captura ambas y deja el
documento marcado como cifrado (`descifrado=False`, `motivo_cifrado`), con
`datos_stream`/`contenido_pagina` devolviendo `b''` como antes.

Diseño BF/emisión: al final del módulo, `InterfazCifradoBF` describe las
operaciones que necesita el lector Brainfuck y despacha a los emisores BF
reales de `cifrado_bf.py` (RC4, MD5, md5_iter50, clave por objeto, claves
R2..R4 y AES-128/AES-256 CBC).  `ruta_bf_recomendada` devuelve 'bf' para
R2, R3, R4 RC4 y R4 AESV2, y 'python' para R5/R6 (SHA-2 pendiente).  Ver
CIFRADO.md y CIFRADO_BF.md.
"""

from __future__ import annotations

import hashlib
import os
import struct
import unicodedata

__all__ = [
    'ErrorCifrado', 'CifradoNoSoportado', 'ContrasenaIncorrecta',
    'PAD', 'PAD_BYTES', 'METODOS', 'CIFRADO_NO_SOPORTADO',
    'rc4', 'aes_cifrar_bloque', 'aes_descifrar_bloque',
    'aes_cbc_cifrar', 'aes_cbc_descifrar',
    'aes_cbc_cifrar_pdf', 'aes_cbc_descifrar_pdf',
    'procesar_contrasena_r2_4', 'procesar_contrasena_r5_6',
    'clave_usuario_r2_4', 'clave_propietario_r2_4',
    'calcular_o_r2_4', 'calcular_u_r2_4',
    'hash_r6', 'permisos_dict', 'permiso_por_clave',
    'clave_objeto', 'CifradoEstandar',
    'InterfazCifradoBF', 'operaciones_bf_para', 'ruta_bf_recomendada',
    'emisores_bf_disponibles',
]


class ErrorCifrado(Exception):
    """Error base de cifrado PDF."""


class CifradoNoSoportado(ErrorCifrado):
    """Cifrado válido pero fuera del subconjunto implementado."""


class ContrasenaIncorrecta(ErrorCifrado):
    """Se pidió descifrar sin haber autenticado una contraseña."""


CIFRADO_NO_SOPORTADO = 'cifrado no soportado'

PAD = (b'\x28\xbf\x4e\x5e\x4e\x75\x8a\x41\x64\x00\x4e\x56\xff\xfa'
       b'\x01\x08\x2e\x2e\x00\xb6\xd0\x68\x3e\x80\x2f\x0c\xa9\xfe'
       b'\x64\x53\x69\x7a')
PAD_BYTES = PAD

# Métodos internos normalizados.
METODOS = ('identity', 'rc4', 'aes128', 'aes256')
_CFM_A_METODO = {
    'None': 'identity',
    'V2': 'rc4',
    'AESV2': 'aes128',
    'AESV3': 'aes256',
}


# ===========================================================================
# RC4
# ===========================================================================
def rc4(datos, clave):
    """RC4 simétrico (cifra y descifra). `clave` vacía devuelve los datos."""
    datos = bytes(datos)
    clave = bytes(clave)
    if not clave or not datos:
        return datos
    S = list(range(256))
    j = 0
    lk = len(clave)
    for i in range(256):
        j = (j + S[i] + clave[i % lk]) & 0xFF
        S[i], S[j] = S[j], S[i]
    i = 0
    j = 0
    salida = bytearray(len(datos))
    for k, b in enumerate(datos):
        i = (i + 1) & 0xFF
        j = (j + S[i]) & 0xFF
        S[i], S[j] = S[j], S[i]
        salida[k] = b ^ S[(S[i] + S[j]) & 0xFF]
    return bytes(salida)


# ===========================================================================
# AES en Python puro (128, 192 y 256 bits)
# ===========================================================================
def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p & 0xFF


def _ginv(a):
    if a == 0:
        return 0
    r = 1
    base = a
    e = 254
    while e:
        if e & 1:
            r = _gmul(r, base)
        base = _gmul(base, base)
        e >>= 1
    return r


def _rotl8(x, s):
    return ((x << s) | (x >> (8 - s))) & 0xFF


def _construir_tablas_aes():
    sbox = bytearray(256)
    for x in range(256):
        inv = _ginv(x)
        sbox[x] = (inv ^ _rotl8(inv, 1) ^ _rotl8(inv, 2) ^
                   _rotl8(inv, 3) ^ _rotl8(inv, 4) ^ 0x63) & 0xFF
    isbox = bytearray(256)
    for x, v in enumerate(sbox):
        isbox[v] = x
    mul2 = [_gmul(i, 2) for i in range(256)]
    mul3 = [_gmul(i, 3) for i in range(256)]
    mul9 = [_gmul(i, 9) for i in range(256)]
    mul11 = [_gmul(i, 11) for i in range(256)]
    mul13 = [_gmul(i, 13) for i in range(256)]
    mul14 = [_gmul(i, 14) for i in range(256)]
    # T-tables de cifrado: cada palabra big-endian es una columna (filas 0..3).
    te0 = [((mul2[s] << 24) | (s << 16) | (s << 8) | mul3[s])
           for s in sbox]
    def rotr32(v, n):
        return ((v >> n) | (v << (32 - n))) & 0xFFFFFFFF
    te1 = [rotr32(v, 8) for v in te0]
    te2 = [rotr32(v, 16) for v in te0]
    te3 = [rotr32(v, 24) for v in te0]
    return bytes(sbox), bytes(isbox), mul2, mul3, mul9, mul11, mul13, \
        mul14, te0, te1, te2, te3


(SBOX, INV_SBOX, _MUL2, _MUL3, _MUL9, _MUL11, _MUL13, _MUL14,
 _TE0, _TE1, _TE2, _TE3) = _construir_tablas_aes()
_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B,
         0x36, 0x6C, 0xD8, 0xAB)


def _sub_word(w):
    return ((SBOX[(w >> 24) & 0xFF] << 24) |
            (SBOX[(w >> 16) & 0xFF] << 16) |
            (SBOX[(w >> 8) & 0xFF] << 8) |
            SBOX[w & 0xFF])


def _rot_word(w):
    return ((w << 8) | (w >> 24)) & 0xFFFFFFFF


def _expandir_clave(clave):
    """Devuelve (palabras, nr, claves_ronda_bytes)."""
    clave = bytes(clave)
    if len(clave) not in (16, 24, 32):
        raise ValueError('clave AES inválida: %d bytes' % len(clave))
    nk = len(clave) // 4
    nr = nk + 6
    w = [int.from_bytes(clave[4 * i:4 * i + 4], 'big') for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        temp = w[i - 1]
        if i % nk == 0:
            temp = _sub_word(_rot_word(temp)) ^ (_RCON[i // nk] << 24)
        elif nk > 6 and i % nk == 4:
            temp = _sub_word(temp)
        w.append((w[i - nk] ^ temp) & 0xFFFFFFFF)
    rk_bytes = b''.join(x.to_bytes(4, 'big') for x in w)
    return w, nr, rk_bytes


def aes_cifrar_bloque(bloque, clave):
    """Cifra un bloque AES de 16 bytes; `clave` de 16/24/32 bytes."""
    if len(bloque) != 16:
        raise ValueError('bloque AES de 16 bytes esperado')
    w, nr, _ = _expandir_clave(clave)
    te0, te1, te2, te3 = _TE0, _TE1, _TE2, _TE3
    c0 = int.from_bytes(bloque[0:4], 'big') ^ w[0]
    c1 = int.from_bytes(bloque[4:8], 'big') ^ w[1]
    c2 = int.from_bytes(bloque[8:12], 'big') ^ w[2]
    c3 = int.from_bytes(bloque[12:16], 'big') ^ w[3]
    for r in range(1, nr):
        b = 4 * r
        t0 = (te0[(c0 >> 24) & 0xFF] ^ te1[(c1 >> 16) & 0xFF] ^
              te2[(c2 >> 8) & 0xFF] ^ te3[c3 & 0xFF] ^ w[b])
        t1 = (te0[(c1 >> 24) & 0xFF] ^ te1[(c2 >> 16) & 0xFF] ^
              te2[(c3 >> 8) & 0xFF] ^ te3[c0 & 0xFF] ^ w[b + 1])
        t2 = (te0[(c2 >> 24) & 0xFF] ^ te1[(c3 >> 16) & 0xFF] ^
              te2[(c0 >> 8) & 0xFF] ^ te3[c1 & 0xFF] ^ w[b + 2])
        t3 = (te0[(c3 >> 24) & 0xFF] ^ te1[(c0 >> 16) & 0xFF] ^
              te2[(c1 >> 8) & 0xFF] ^ te3[c2 & 0xFF] ^ w[b + 3])
        c0, c1, c2, c3 = t0, t1, t2, t3
    s = SBOX
    b = 4 * nr
    o0 = (((s[(c0 >> 24) & 0xFF] << 24) | (s[(c1 >> 16) & 0xFF] << 16) |
           (s[(c2 >> 8) & 0xFF] << 8) | s[c3 & 0xFF]) ^ w[b]) & 0xFFFFFFFF
    o1 = (((s[(c1 >> 24) & 0xFF] << 24) | (s[(c2 >> 16) & 0xFF] << 16) |
           (s[(c3 >> 8) & 0xFF] << 8) | s[c0 & 0xFF]) ^ w[b + 1]) & 0xFFFFFFFF
    o2 = (((s[(c2 >> 24) & 0xFF] << 24) | (s[(c3 >> 16) & 0xFF] << 16) |
           (s[(c0 >> 8) & 0xFF] << 8) | s[c1 & 0xFF]) ^ w[b + 2]) & 0xFFFFFFFF
    o3 = (((s[(c3 >> 24) & 0xFF] << 24) | (s[(c0 >> 16) & 0xFF] << 16) |
           (s[(c1 >> 8) & 0xFF] << 8) | s[c2 & 0xFF]) ^ w[b + 3]) & 0xFFFFFFFF
    return (o0.to_bytes(4, 'big') + o1.to_bytes(4, 'big') +
            o2.to_bytes(4, 'big') + o3.to_bytes(4, 'big'))


def _inv_shift_rows(s):
    # s indexada como col*4 + row (column-major).
    t = list(s)
    for col in range(4):
        for row in range(4):
            s[col * 4 + row] = t[((col - row) % 4) * 4 + row]


def _inv_mix_columns(s):
    for col in range(4):
        i = col * 4
        a0, a1, a2, a3 = s[i], s[i + 1], s[i + 2], s[i + 3]
        s[i] = (_MUL14[a0] ^ _MUL11[a1] ^ _MUL13[a2] ^ _MUL9[a3]) & 0xFF
        s[i + 1] = (_MUL9[a0] ^ _MUL14[a1] ^ _MUL11[a2] ^ _MUL13[a3]) & 0xFF
        s[i + 2] = (_MUL13[a0] ^ _MUL9[a1] ^ _MUL14[a2] ^ _MUL11[a3]) & 0xFF
        s[i + 3] = (_MUL11[a0] ^ _MUL13[a1] ^ _MUL9[a2] ^ _MUL14[a3]) & 0xFF


def aes_descifrar_bloque(bloque, clave):
    """Descifra un bloque AES de 16 bytes; `clave` de 16/24/32 bytes."""
    if len(bloque) != 16:
        raise ValueError('bloque AES de 16 bytes esperado')
    _, nr, rk = _expandir_clave(clave)
    s = [bloque[i] ^ rk[nr * 16 + i] for i in range(16)]
    isb = INV_SBOX
    for r in range(nr - 1, 0, -1):
        _inv_shift_rows(s)
        s = [isb[x] for x in s]
        base = r * 16
        s = [s[i] ^ rk[base + i] for i in range(16)]
        _inv_mix_columns(s)
    _inv_shift_rows(s)
    s = [isb[x] for x in s]
    return bytes(s[i] ^ rk[i] for i in range(16))


def _aes_cbc_cifrar_con_w(datos, w, nr, iv):
    """Núcleo AES-CBC rápido con palabras de clave ya expandidas."""
    if not datos:
        return b''
    te0, te1, te2, te3 = _TE0, _TE1, _TE2, _TE3
    sbox = SBOX
    pack = struct.pack
    unpack = struct.unpack
    nbloques = len(datos) // 16
    pw = unpack('>%dI' % (nbloques * 4), datos)
    p0, p1, p2, p3 = unpack('>4I', bytes(iv))
    out = []
    append = out.append
    for off in range(0, nbloques * 4, 4):
        c0 = pw[off] ^ p0 ^ w[0]
        c1 = pw[off + 1] ^ p1 ^ w[1]
        c2 = pw[off + 2] ^ p2 ^ w[2]
        c3 = pw[off + 3] ^ p3 ^ w[3]
        for r in range(1, nr):
            b = 4 * r
            t0 = (te0[(c0 >> 24) & 0xFF] ^ te1[(c1 >> 16) & 0xFF] ^
                  te2[(c2 >> 8) & 0xFF] ^ te3[c3 & 0xFF] ^ w[b])
            t1 = (te0[(c1 >> 24) & 0xFF] ^ te1[(c2 >> 16) & 0xFF] ^
                  te2[(c3 >> 8) & 0xFF] ^ te3[c0 & 0xFF] ^ w[b + 1])
            t2 = (te0[(c2 >> 24) & 0xFF] ^ te1[(c3 >> 16) & 0xFF] ^
                  te2[(c0 >> 8) & 0xFF] ^ te3[c1 & 0xFF] ^ w[b + 2])
            t3 = (te0[(c3 >> 24) & 0xFF] ^ te1[(c0 >> 16) & 0xFF] ^
                  te2[(c1 >> 8) & 0xFF] ^ te3[c2 & 0xFF] ^ w[b + 3])
            c0, c1, c2, c3 = t0, t1, t2, t3
        b = 4 * nr
        o0 = (((sbox[(c0 >> 24) & 0xFF] << 24) |
               (sbox[(c1 >> 16) & 0xFF] << 16) |
               (sbox[(c2 >> 8) & 0xFF] << 8) | sbox[c3 & 0xFF]) ^ w[b]) & 0xFFFFFFFF
        o1 = (((sbox[(c1 >> 24) & 0xFF] << 24) |
               (sbox[(c2 >> 16) & 0xFF] << 16) |
               (sbox[(c3 >> 8) & 0xFF] << 8) | sbox[c0 & 0xFF]) ^ w[b + 1]) & 0xFFFFFFFF
        o2 = (((sbox[(c2 >> 24) & 0xFF] << 24) |
               (sbox[(c3 >> 16) & 0xFF] << 16) |
               (sbox[(c0 >> 8) & 0xFF] << 8) | sbox[c1 & 0xFF]) ^ w[b + 2]) & 0xFFFFFFFF
        o3 = (((sbox[(c3 >> 24) & 0xFF] << 24) |
               (sbox[(c0 >> 16) & 0xFF] << 16) |
               (sbox[(c1 >> 8) & 0xFF] << 8) | sbox[c2 & 0xFF]) ^ w[b + 3]) & 0xFFFFFFFF
        append(pack('>4I', o0, o1, o2, o3))
        p0, p1, p2, p3 = o0, o1, o2, o3
    return b''.join(out)


def _aes_cbc_descifrar_con_w(datos, w, nr, iv):
    """Núcleo AES-CBC de descifrado con palabras de clave expandidas."""
    if not datos:
        return b''
    rk = b''.join(x.to_bytes(4, 'big') for x in w)
    isb = INV_SBOX
    prev = bytes(iv)
    out = bytearray()
    for off in range(0, len(datos), 16):
        bloque = datos[off:off + 16]
        s = [bloque[i] ^ rk[nr * 16 + i] for i in range(16)]
        for r in range(nr - 1, 0, -1):
            _inv_shift_rows(s)
            s = [isb[x] for x in s]
            base = r * 16
            s = [s[i] ^ rk[base + i] for i in range(16)]
            _inv_mix_columns(s)
        _inv_shift_rows(s)
        s = [isb[x] for x in s]
        plano = bytes(s[i] ^ rk[i] for i in range(16))
        out += bytes(a ^ b for a, b in zip(plano, prev))
        prev = bloque
    return bytes(out)


def aes_cbc_cifrar(datos, clave, iv, relleno=False):
    """AES-CBC. Con `relleno=True` añade PKCS#7 hasta múltiplo de 16."""
    datos = bytes(datos)
    if relleno:
        n = 16 - (len(datos) % 16)
        datos += bytes([n]) * n
    elif len(datos) % 16:
        raise ValueError('AES-CBC sin relleno exige múltiplo de 16 bytes')
    w, nr, _ = _expandir_clave(clave)
    return _aes_cbc_cifrar_con_w(datos, w, nr, iv)


def aes_cbc_descifrar(datos, clave, iv, quitar_relleno=False):
    """AES-CBC. Con `quitar_relleno=True` valida y quita PKCS#7."""
    datos = bytes(datos)
    if not datos:
        return b''
    if len(datos) % 16:
        raise ValueError('AES-CBC exige múltiplo de 16 bytes')
    w, nr, _ = _expandir_clave(clave)
    out = _aes_cbc_descifrar_con_w(datos, w, nr, iv)
    if quitar_relleno:
        return _quitar_pkcs7(out)
    return out


def _quitar_pkcs7(datos):
    if not datos:
        return datos
    n = datos[-1]
    if 1 <= n <= 16 and n <= len(datos) and datos[-n:] == bytes([n]) * n:
        return datos[:-n]
    return datos


def aes_cbc_cifrar_pdf(datos, clave, iv):
    """Cifrado AES de PDF: CBC + relleno PKCS#7 (siempre divisible en 16)."""
    return aes_cbc_cifrar(datos, clave, iv, relleno=True)


def aes_cbc_descifrar_pdf(datos, clave, iv):
    """Descifrado AES de PDF: tolera longitudes no múltiplo de 16."""
    datos = bytes(datos)
    if not datos:
        return b''
    resto = len(datos) % 16
    if resto:
        datos = datos[:len(datos) - resto]
    if not datos:
        return b''
    return aes_cbc_descifrar(datos, clave, iv, quitar_relleno=True)


def _aes_256_unwrap(clave_intermedia, datos_bloque):
    """Descifra /UE o /OE: AES-256-CBC, IV cero, sin relleno (32 bytes)."""
    if len(datos_bloque) != 32:
        raise CifradoNoSoportado('/UE o /OE no mide 32 bytes')
    return aes_cbc_descifrar(datos_bloque, clave_intermedia,
                             b'\x00' * 16, quitar_relleno=False)


# ===========================================================================
# Contraseñas y algoritmos de derivación R2..R6
# ===========================================================================
def _bytes_contrasena(contrasena):
    if contrasena is None:
        return b''
    if isinstance(contrasena, (bytes, bytearray, memoryview)):
        return bytes(contrasena)
    if isinstance(contrasena, str):
        return contrasena.encode('latin-1', 'replace')
    raise TypeError('contraseña debe ser str o bytes')


def procesar_contrasena_r2_4(contrasena):
    """Algoritmo 2: trunca a 32 bytes y rellena con PAD hasta 32."""
    b = _bytes_contrasena(contrasena)[:32]
    return (b + PAD)[:32]


def _saslprep_simple(texto):
    """SASLprep aproximado: NFKC, mapeos comunes y caracteres prohibidos.

    No implementa tablas de bidireccionalidad completas; cubre los casos
    prácticos (texto ASCII/Unicode normalizado) sin dependencias.
    """
    fuera = set('\u00ad\u1806\u034f\u180b\u180c\u180d\u200b\u200c\u200d'
                '\u2060\ufeff')
    res = []
    for ch in texto:
        if ch in fuera:
            continue
        if ch == '\u00a0':
            res.append(' ')
        else:
            res.append(ch)
    s = unicodedata.normalize('NFKC', ''.join(res))
    # Prohibidos de SASLprep que aparecen en texto normal.
    for ch in s:
        if ch in '\u0000\u0001\u0002\u0003\u0004\u0005\u0006\u0007\u0008':
            raise ValueError('carácter prohibido en SASLprep')
    return s


def procesar_contrasena_r5_6(contrasena, r=6):
    """Contraseña UTF-8 para R5/R6, truncada a 127 bytes (SASLprep en R6)."""
    if isinstance(contrasena, str):
        if r >= 6:
            try:
                texto = _saslprep_simple(contrasena)
            except Exception:
                texto = contrasena
        else:
            texto = contrasena
        b = texto.encode('utf-8')
    elif contrasena is None:
        b = b''
    else:
        b = bytes(contrasena)
    return b[:127]


def _clave_desde_pad(padded, o, p, id0, r, n, encrypt_metadata=True):
    h = hashlib.md5()
    h.update(padded[:32])
    h.update(bytes(o)[:32])
    h.update((int(p) & 0xFFFFFFFF).to_bytes(4, 'little'))
    h.update(bytes(id0 or b''))
    if r >= 4 and not encrypt_metadata:
        h.update(b'\xff\xff\xff\xff')
    digest = h.digest()
    if r >= 3:
        for _ in range(50):
            digest = hashlib.md5(digest[:n]).digest()
    return digest[:n]


def clave_usuario_r2_4(contrasena, o, p, id0, r, n=5, encrypt_metadata=True):
    """Algoritmo 2 (usuario): clave de fichero de n bytes (5..16)."""
    if r == 2:
        n = 5
    if isinstance(contrasena, (bytes, bytearray, memoryview)) and \
            len(contrasena) == 32:
        padded = bytes(contrasena)
    else:
        padded = procesar_contrasena_r2_4(contrasena)
    return _clave_desde_pad(padded, o, p, id0, r, n, encrypt_metadata)


def clave_propietario_r2_4(contrasena, o, p, id0, r, n=5,
                            encrypt_metadata=True):
    """Clave de fichero derivada de la contraseña de propietario (alg. 3)."""
    if r == 2:
        n = 5
    padded = procesar_contrasena_r2_4(contrasena)
    digest = hashlib.md5(padded).digest()
    if r >= 3:
        for _ in range(50):
            digest = hashlib.md5(digest).digest()
    clave_owner = digest[:n]
    o = bytes(o)
    if len(o) < 32:
        o = (o + b'\x00' * 32)[:32]
    else:
        o = o[:32]
    if r == 2:
        usuario_pad = rc4(o, clave_owner)
    else:
        usuario_pad = o
        for i in range(19, 0, -1):
            usuario_pad = rc4(usuario_pad, bytes(b ^ i for b in clave_owner))
        usuario_pad = rc4(usuario_pad, clave_owner)
    return _clave_desde_pad(usuario_pad, o, p, id0, r, n, encrypt_metadata)


def calcular_o_r2_4(contrasena_propietario, contrasena_usuario, r, n=5):
    """Algoritmo 3: entrada /O (32 bytes) a partir de las contraseñas."""
    if r == 2:
        n = 5
    prop = procesar_contrasena_r2_4(contrasena_propietario)
    usr = procesar_contrasena_r2_4(contrasena_usuario)
    digest = hashlib.md5(prop).digest()
    if r >= 3:
        for _ in range(50):
            digest = hashlib.md5(digest).digest()
    clave = digest[:n]
    res = rc4(usr, clave)
    if r >= 3:
        for i in range(1, 20):
            res = rc4(res, bytes(b ^ i for b in clave))
    return res


def calcular_u_r2_4(clave, id0, r):
    """Algoritmo 4/5: entrada /U (32 bytes) y comprobación por prefijo."""
    if r == 2:
        return rc4(PAD, clave)
    digest = hashlib.md5(PAD + bytes(id0 or b'')).digest()
    res = rc4(digest, clave)
    for i in range(1, 20):
        res = rc4(res, bytes(b ^ i for b in clave))
    return res + b'\x00' * 16


def _u_valida_u(clave, u, id0, r):
    u = bytes(u)
    if r == 3:
        # Algoritmo 5 heredado de R3: comparar 16 bytes; algunos visores
        # escriben sólo 16.  R4 se valida igual (algoritmo 5 de R4).
        esperado = calcular_u_r2_4(clave, id0, r)[:16]
        return len(u) >= 16 and u[:16] == esperado
    if r == 2:
        esperado = calcular_u_r2_4(clave, id0, 2)
        return len(u) >= 32 and u[:32] == esperado
    esperado = calcular_u_r2_4(clave, id0, r)[:16]
    return len(u) >= 16 and u[:16] == esperado


def hash_r6(contrasena, sal, u=b'', r=6):
    """Algoritmo 2.B (R6) / SHA-256 (R5) para /U, /O, /UE y /OE."""
    pw = bytes(contrasena)
    sal = bytes(sal)
    u = bytes(u) if u else b''
    if r <= 5:
        return hashlib.sha256(pw + sal + u).digest()
    k = hashlib.sha256(pw + sal + u).digest()
    i = 0
    while True:
        k1 = (pw + k + u) * 64
        e = aes_cbc_cifrar(k1[:len(k1) - (len(k1) % 16)],
                           k[:16], k[16:32], relleno=False)
        # k1 siempre es múltiplo de 16: len(pw)<=127, len(k) 32..64,
        # len(u) 0 o 48; el producto por 64 no necesita recorte.
        i += 1
        s = sum(e[:16]) % 3
        if s == 0:
            k = hashlib.sha256(e).digest()
        elif s == 1:
            k = hashlib.sha384(e).digest()
        else:
            k = hashlib.sha512(e).digest()
        if i >= 64 and e[-1] <= i - 32:
            break
    return k[:32]


def _auth_usuario_r5_6(contrasena, u, ue, r):
    u = bytes(u)
    if len(u) != 48:
        raise CifradoNoSoportado('/U de R%d debe medir 48 bytes' % r)
    pw = procesar_contrasena_r5_6(contrasena, r)
    sal_valid = u[32:40]
    sal_clave = u[40:48]
    if hash_r6(pw, sal_valid, b'', r) != u[:32]:
        return None
    intermedia = hash_r6(pw, sal_clave, b'', r)
    return _aes_256_unwrap(intermedia, ue)


def _auth_propietario_r5_6(contrasena, o, oe, u, r):
    o = bytes(o)
    u = bytes(u)
    if len(o) != 48:
        raise CifradoNoSoportado('/O de R%d debe medir 48 bytes' % r)
    pw = procesar_contrasena_r5_6(contrasena, r)
    sal_valid = o[32:40]
    sal_clave = o[40:48]
    if hash_r6(pw, sal_valid, u, r) != o[:32]:
        return None
    intermedia = hash_r6(pw, sal_clave, u, r)
    return _aes_256_unwrap(intermedia, oe)


def permisos_dict(p):
    """Bits de /P (entero con signo de 32 bits) a diccionario de permisos."""
    pu = int(p) & 0xFFFFFFFF
    return {
        'imprimir': bool(pu & (1 << 2)),
        'modificar': bool(pu & (1 << 3)),
        'copiar': bool(pu & (1 << 4)),
        'anotar': bool(pu & (1 << 5)),
        'rellenar': bool(pu & (1 << 8)),
        'accesibilidad': bool(pu & (1 << 9)),
        'ensamblar': bool(pu & (1 << 10)),
        'imprimir_alta': bool(pu & (1 << 11)),
    }


def permiso_por_clave(p, clave):
    return permisos_dict(p).get(str(clave).lower(), False)


def clave_objeto(clave_archivo, num, gen=0, aes=False):
    """Algoritmo 1: clave por objeto para R2..R4 (RC4 o AES-128)."""
    datos = (bytes(clave_archivo) + (int(num) & 0xFFFFFF).to_bytes(3, 'little') +
             (int(gen) & 0xFFFF).to_bytes(2, 'little'))
    if aes:
        datos += b'sAlT'
    digest = hashlib.md5(datos).digest()
    return digest[:min(len(clave_archivo) + 5, 16)]


# ===========================================================================
# Handler /Standard
# ===========================================================================
def _nombre(valor, defecto=''):
    if valor is None:
        return defecto
    return str(valor).lstrip('/')


def _int_seguro(valor, defecto=None):
    if isinstance(valor, bool):
        return defecto
    if isinstance(valor, int):
        return valor
    if isinstance(valor, float) and valor.is_integer():
        return int(valor)
    if isinstance(valor, str):
        try:
            return int(valor.strip())
        except ValueError:
            return defecto
    return defecto


def _bytes_o_none(valor):
    if isinstance(valor, (bytes, bytearray, memoryview)):
        return bytes(valor)
    return None


class CifradoEstandar:
    """Security handler /Filter /Standard (R2..R6) con estado de autenticación.

    Se construye con el diccionario /Encrypt ya resuelto (dict de Python,
    valores cadenas como bytes y nombres como str/NombrePDF) y el primer
    elemento de /ID del trailer (`id0`).  El constructor valida el
    diccionario y lanza `CifradoNoSoportado` si el filtro, la versión, la
    revisión o el CFM no se implementan.  `autenticar(contrasena)` prueba
    como usuario y, si falla, como propietario; no lanza por contraseña
    incorrecta (devuelve None).
    """

    def __init__(self, dic, id0=b'', contrasena=None):
        if not isinstance(dic, dict):
            raise CifradoNoSoportado('diccionario /Encrypt inválido')
        self.dic = dict(dic)
        self.id0 = bytes(id0) if isinstance(id0, (bytes, bytearray, memoryview)) \
            else (str(id0).encode('latin-1', 'replace') if id0 else b'')
        self.filtro = _nombre(dic.get('Filter'))
        self.v = _int_seguro(dic.get('V'))
        self.r = _int_seguro(dic.get('R'))
        self.p = _int_seguro(dic.get('P'), -4)
        self.encrypt_metadata = dic.get('EncryptMetadata', True)
        if isinstance(self.encrypt_metadata, str):
            self.encrypt_metadata = self.encrypt_metadata.lower() != 'false'
        self.encrypt_metadata = bool(self.encrypt_metadata)
        self.o = _bytes_o_none(dic.get('O')) or b''
        self.u = _bytes_o_none(dic.get('U')) or b''
        self.oe = _bytes_o_none(dic.get('OE')) or b''
        self.ue = _bytes_o_none(dic.get('UE')) or b''
        self.perms = _bytes_o_none(dic.get('Perms')) or b''
        if 'Length' in dic:
            self.length_dic = _int_seguro(dic.get('Length'), None)
        else:
            self.length_dic = None
        self._length_ausente = self.length_dic is None
        self.cf = dic.get('CF') if isinstance(dic.get('CF'), dict) else {}
        self.stmf = _nombre(dic.get('StmF'), 'Identity')
        self.strf = _nombre(dic.get('StrF'), 'Identity')
        self.autenticado = False
        self.tipo_autenticacion = None
        self.clave = None
        self.perms_validos = None
        self.longitud_bits = None
        self.metodo_cadenas = 'identity'
        self.metodo_streams = 'identity'
        self.clave_bits_cadenas = 0
        self.clave_bits_streams = 0
        self._validar()
        if contrasena is not None:
            self.autenticar(contrasena)

    # -- validación ---------------------------------------------------------
    def _validar(self):
        if self.filtro and self.filtro not in ('Standard', 'Encryption'):
            raise CifradoNoSoportado('filtro de seguridad /%s no soportado '
                                     '(sólo /Standard)' % self.filtro)
        if self.filtro == '':
            raise CifradoNoSoportado('diccionario /Encrypt sin /Filter')
        if self.v not in (1, 2, 4, 5):
            raise CifradoNoSoportado('versión V=%r no soportada' % (self.v,))
        if self.r not in (2, 3, 4, 5, 6):
            raise CifradoNoSoportado('revisión R=%r no soportada' % (self.r,))
        combinaciones = {(1, 2), (2, 3), (2, 4), (4, 4), (5, 5), (5, 6)}
        if (self.v, self.r) not in combinaciones:
            raise CifradoNoSoportado('combinación V=%d R=%d no soportada'
                                     % (self.v, self.r))
        if self.r == 2:
            self.length_dic = 40
        elif self.length_dic is None:
            # Tabla 20: /Length por defecto 40 bits; si V=4 usa AESV2 y
            # falta /Length, más abajo se eleva a 128 (AESV2 exige 128).
            self.length_dic = 40
        if self.r <= 4:
            if len(self.o) < 32 or len(self.u) < 32:
                raise CifradoNoSoportado('/O y /U deben medir al menos 32 '
                                         'bytes (miden %d y %d)'
                                         % (len(self.o), len(self.u)))
            self.o = self.o[:32] if self.r == 2 or len(self.o) >= 32 else self.o
            # R2..R4: O siempre 32 bytes; U puede ser 32 (R2/R3) o 16+16.
            self.o = self.o[:32]
            if self.r == 2:
                if self.length_dic != 40:
                    self.length_dic = 40
            bits = self.length_dic
            if bits not in (40, 48, 56, 64, 72, 80, 88, 96, 104, 112,
                            120, 128) or bits % 8:
                raise CifradoNoSoportado('longitud /Length %r bits inválida'
                                         % (bits,))
            self.longitud_bits = bits
            if self.v in (1, 2):
                self.metodo_cadenas = 'rc4'
                self.metodo_streams = 'rc4'
                self.clave_bits_cadenas = bits
                self.clave_bits_streams = bits
            else:
                self.metodo_streams, self.clave_bits_streams = \
                    self._metodo_cf(self.stmf)
                self.metodo_cadenas, self.clave_bits_cadenas = \
                    self._metodo_cf(self.strf)
                if self.metodo_streams == 'aes256' or \
                        self.metodo_cadenas == 'aes256':
                    raise CifradoNoSoportado('AESV3 require V=5 R>=5')
                if self.metodo_streams == 'aes128' or \
                        self.metodo_cadenas == 'aes128':
                    if self._length_ausente and self.length_dic == 40:
                        self.length_dic = 128
                    if self.length_dic != 128:
                        raise CifradoNoSoportado('AESV2 exige /Length 128')
        else:
            # V=5, R=5/6: AES-256.
            if len(self.o) != 48 or len(self.u) != 48:
                raise CifradoNoSoportado('/O y /U de R%d deben medir 48 '
                                         'bytes' % self.r)
            if len(self.oe) != 32 or len(self.ue) != 32:
                raise CifradoNoSoportado('/OE y /UE de R%d deben medir 32 '
                                         'bytes' % self.r)
            if self.perms and len(self.perms) != 16:
                raise CifradoNoSoportado('/Perms debe medir 16 bytes')
            self.longitud_bits = 256
            self.metodo_streams, self.clave_bits_streams = \
                self._metodo_cf(self.stmf, aes256_defecto=True)
            self.metodo_cadenas, self.clave_bits_cadenas = \
                self._metodo_cf(self.strf, aes256_defecto=True)
            if 'aes128' in (self.metodo_streams, self.metodo_cadenas) or \
                    'rc4' in (self.metodo_streams, self.metodo_cadenas):
                # Un CFM V2/AESV2 con V=5 no es válido en el estándar.
                raise CifradoNoSoportado('V=5 con CFM distinto de AESV3')
            for m in (self.metodo_streams, self.metodo_cadenas):
                if m not in ('identity', 'aes256'):
                    raise CifradoNoSoportado('método R5/R6 no soportado')

    def _metodo_cf(self, nombre, aes256_defecto=False):
        nombre = _nombre(nombre, 'Identity')
        if nombre in ('Identity', ''):
            return 'identity', 0
        if nombre not in self.cf:
            if aes256_defecto:
                return 'aes256', 256
            raise CifradoNoSoportado('filtro de criptografía /%s no está '
                                     'en /CF' % nombre)
        entrada = self.cf.get(nombre)
        if not isinstance(entrada, dict):
            raise CifradoNoSoportado('entrada /CF /%s inválida' % nombre)
        cfm = _nombre(entrada.get('CFM'), 'None')
        if cfm not in _CFM_A_METODO:
            raise CifradoNoSoportado('CFM /%s no soportado' % cfm)
        metodo = _CFM_A_METODO[cfm]
        if metodo == 'identity':
            return 'identity', 0
        if metodo == 'aes256':
            return 'aes256', 256
        if metodo == 'aes128':
            return 'aes128', 128
        # RC4 con /V2: /Length en /CF en bytes (16 típico); tolerar bits.
        lb = _int_seguro(entrada.get('Length'), None)
        if lb is None:
            bits = self.length_dic if self.length_dic in (
                40, 48, 56, 64, 72, 80, 88, 96, 104, 112, 120, 128) else 128
        elif lb <= 32:
            bits = lb * 8
        else:
            bits = lb
        if bits not in (40, 48, 56, 64, 72, 80, 88, 96, 104, 112, 120, 128):
            raise CifradoNoSoportado('longitud RC4 de /%s (%r) inválida'
                                     % (nombre, lb))
        return 'rc4', bits

    # -- autenticación ------------------------------------------------------
    def autenticar(self, contrasena=b''):
        """Prueba la contraseña como usuario y luego como propietario.

        Devuelve 'usuario', 'propietario' o None; actualiza `autenticado`,
        `tipo_autenticacion` y `clave`.  No lanza por contraseña incorrecta.
        """
        self.autenticado = False
        self.tipo_autenticacion = None
        self.clave = None
        if self.r <= 4:
            return self._autenticar_r2_4(contrasena)
        return self._autenticar_r5_6(contrasena)

    def _autenticar_r2_4(self, contrasena):
        n = self.longitud_bits // 8
        clave = clave_usuario_r2_4(contrasena, self.o, self.p, self.id0,
                                   self.r, n, self.encrypt_metadata)
        if _u_valida_u(clave, self.u, self.id0, self.r):
            self._fijar_clave(clave, 'usuario')
            return 'usuario'
        # Propietario: probar también con la contraseña vacía si no se dio.
        try:
            clave_own = clave_propietario_r2_4(contrasena, self.o, self.p,
                                               self.id0, self.r, n,
                                               self.encrypt_metadata)
        except Exception:
            return None
        if _u_valida_u(clave_own, self.u, self.id0, self.r):
            self._fijar_clave(clave_own, 'propietario')
            return 'propietario'
        return None

    def _autenticar_r5_6(self, contrasena):
        try:
            clave = _auth_usuario_r5_6(contrasena, self.u, self.ue, self.r)
        except Exception:
            clave = None
        if clave is not None:
            self._fijar_clave(clave, 'usuario')
            return 'usuario'
        try:
            clave = _auth_propietario_r5_6(contrasena, self.o, self.oe,
                                           self.u, self.r)
        except Exception:
            clave = None
        if clave is not None:
            self._fijar_clave(clave, 'propietario')
            return 'propietario'
        return None

    def _fijar_clave(self, clave, tipo):
        self.clave = bytes(clave)
        self.autenticado = True
        self.tipo_autenticacion = tipo
        self.perms_validos = self._comprobar_perms()

    def _comprobar_perms(self):
        if self.r < 5:
            return None
        if len(self.perms) != 16 or self.clave is None:
            return None
        try:
            plano = aes_descifrar_bloque(self.perms, self.clave)
        except Exception:
            return False
        return plano[9:12] == b'adb'

    def _exigir_clave(self):
        if not self.autenticado or self.clave is None:
            raise ContrasenaIncorrecta('cifrado sin contraseña válida')
        return self.clave

    # -- permisos -----------------------------------------------------------
    def permisos(self):
        return permisos_dict(self.p)

    def puede(self, clave):
        return bool(permisos_dict(self.p).get(str(clave).lower(), False))

    def permisos_dict(self):
        return permisos_dict(self.p)

    # -- clave por objeto y descifrado -------------------------------------
    def _metodo_para(self, tipo, es_metadata):
        metodo = self.metodo_streams if tipo == 'stream' else self.metodo_cadenas
        if es_metadata and not self.encrypt_metadata:
            return 'identity'
        return metodo

    def _bits_para(self, tipo):
        return (self.clave_bits_streams if tipo == 'stream'
                else self.clave_bits_cadenas)

    def _clave_objeto_para(self, num, gen, metodo, tipo):
        clave = self._exigir_clave()
        if metodo == 'aes256':
            return clave
        aes = metodo == 'aes128'
        return clave_objeto(clave, num, gen, aes=aes)

    def _transformar(self, datos, num, gen, tipo, es_metadata, cifrar):
        datos = bytes(datos)
        metodo = self._metodo_para(tipo, es_metadata)
        if metodo == 'identity' or not datos:
            return datos
        if metodo == 'rc4':
            clave = self._exigir_clave()
            # Algoritmo 1: la clave por objeto mide min(n+5, 16) bytes
            # (no se recorta a n); RC4 usa esos bytes completos.
            k = clave_objeto(clave, num, gen, aes=False)
            return rc4(datos, k)
        if metodo == 'aes128':
            k = self._clave_objeto_para(num, gen, 'aes128', tipo)
            if cifrar:
                return _aes_cifrar_objeto(datos, k)
            if len(datos) < 16:
                return b''
            iv = datos[:16]
            return aes_cbc_descifrar_pdf(datos[16:], k, iv)
        if metodo == 'aes256':
            if cifrar:
                return _aes_cifrar_objeto(datos, self._exigir_clave())
            if len(datos) < 16:
                return b''
            iv = datos[:16]
            return aes_cbc_descifrar_pdf(datos[16:], self._exigir_clave(), iv)
        raise CifradoNoSoportado('método %r no soportado' % (metodo,))

    def descifrar(self, datos, num, gen=0, tipo='stream',
                  es_metadata=False):
        return self._transformar(datos, num, gen, tipo, es_metadata, False)

    def cifrar(self, datos, num, gen=0, tipo='stream', es_metadata=False):
        return self._transformar(datos, num, gen, tipo, es_metadata, True)

    def descifrar_cadena(self, datos, num, gen=0, es_metadata=False):
        return self._transformar(datos, num, gen, 'cadena', es_metadata,
                                 False)

    def descifrar_stream(self, datos, num, gen=0, es_metadata=False):
        return self._transformar(datos, num, gen, 'stream', es_metadata,
                                 False)

    def cifrar_cadena(self, datos, num, gen=0, es_metadata=False):
        return self._transformar(datos, num, gen, 'cadena', es_metadata, True)

    def cifrar_stream(self, datos, num, gen=0, es_metadata=False):
        return self._transformar(datos, num, gen, 'stream', es_metadata, True)

    def resumen(self):
        return {
            'filtro': self.filtro, 'v': self.v, 'r': self.r,
            'longitud_bits': self.longitud_bits,
            'metodo_cadenas': self.metodo_cadenas,
            'metodo_streams': self.metodo_streams,
            'cifrar_metadatos': self.encrypt_metadata,
            'autenticado': self.autenticado,
            'tipo_contrasena': self.tipo_autenticacion,
            'perms_validos': self.perms_validos,
            'permisos': self.permisos_dict(),
        }

    # -- construcción para pruebas / emisión --------------------------------
    @classmethod
    def desde_diccionario(cls, dic, id0=b'', contrasena=None):
        return cls(dic, id0=id0, contrasena=contrasena)

    @classmethod
    def crear(cls, r=4, contrasena_usuario=b'',
              contrasena_propietario=None, id0=b'0123456789abcdef',
              p=-4, bits=128, cifrar_metadatos=True, metodo=None,
              clave_fichero=None):
        """Genera `(cifrado, dic_encrypt)` para pruebas o emisión de PDFs.

        `r`: 2 (RC4-40), 3 (RC4), 4 (RC4 o AES-128), 5/6 (AES-256).
        `metodo`: 'rc4' | 'aes128' | 'aes256' | 'identity' (defecto según R).
        El `cifrado` devuelto ya está autenticado con la clave de fichero.
        """
        if contrasena_propietario is None:
            contrasena_propietario = contrasena_usuario
        if isinstance(id0, str):
            id0 = id0.encode('latin-1', 'replace')
        else:
            id0 = bytes(id0)
        if r in (2, 3):
            if metodo is None:
                metodo = 'rc4'
            if metodo != 'rc4':
                raise ValueError('R%d sólo admite RC4' % r)
            if r == 2:
                bits = 40
                v = 1
            else:
                v = 2
            n = bits // 8
            if n not in range(5, 17):
                raise ValueError('bits RC4 inválidos')
            o = calcular_o_r2_4(contrasena_propietario, contrasena_usuario,
                                r, n)
            # La clave se deriva con el O recién calculado; U depende de ella.
            clave = clave_usuario_r2_4(contrasena_usuario, o, p, id0, r, n,
                                       cifrar_metadatos)
            u = calcular_u_r2_4(clave, id0, r)
            dic = {b'Filter': 'Standard', b'V': v, b'R': r,
                   b'Length': bits, b'O': o, b'U': u, b'P': int(p)}
            if r >= 4 and not cifrar_metadatos:
                dic[b'EncryptMetadata'] = False
            dic = _normalizar_claves(dic)
            cif = cls(dic, id0=id0)
            # Ya conocemos la clave de fichero: no repetir la autenticación.
            cif._fijar_clave(clave, 'usuario')
            return cif, dic
        if r == 4:
            if metodo is None:
                metodo = 'aes128'
            cfm = {'rc4': 'V2', 'aes128': 'AESV2', 'identity': None}.get(
                metodo)
            if metodo == 'aes256':
                raise ValueError('AES-256 requiere r=5 o 6')
            if cfm is None and metodo != 'identity':
                raise ValueError('método inválido')
            if metodo == 'rc4' and bits not in range(40, 129, 8):
                raise ValueError('bits RC4 inválidos')
            if metodo == 'aes128':
                bits = 128
            n = 16 if metodo in ('aes128', 'identity') else bits // 8
            if metodo == 'identity':
                # clave de 128 bits para algoritmo 2/3 aunque no se use
                n = 16
            o = calcular_o_r2_4(contrasena_propietario, contrasena_usuario,
                                4, n)
            clave = clave_usuario_r2_4(contrasena_usuario, o, p, id0, 4, n,
                                       cifrar_metadatos)
            u = calcular_u_r2_4(clave, id0, 4)
            if metodo == 'identity':
                cf = {'StdCF': {b'CFM': 'None', b'AuthEvent': 'DocOpen',
                                 b'Length': 16}}
                stmf = 'StdCF'
                strf = 'StdCF'
            else:
                cf = {'StdCF': {b'CFM': cfm, b'AuthEvent': 'DocOpen',
                                 b'Length': n}}
                stmf = 'StdCF'
                strf = 'StdCF'
            dic = {b'Filter': 'Standard', b'V': 4, b'R': 4,
                   b'Length': bits if metodo != 'identity' else 128,
                   b'O': o, b'U': u, b'P': int(p), b'CF': cf,
                   b'StmF': stmf, b'StrF': strf}
            if not cifrar_metadatos:
                dic[b'EncryptMetadata'] = False
            dic = _normalizar_claves(dic)
            cif = cls(dic, id0=id0)
            cif._fijar_clave(clave, 'usuario')
            return cif, dic
        if r in (5, 6):
            if metodo is None:
                metodo = 'aes256'
            if metodo == 'identity':
                cf = {'StdCF': {b'CFM': 'None', b'AuthEvent': 'DocOpen',
                                 b'Length': 16}}
                stmf = 'StdCF'
                strf = 'StdCF'
            elif metodo == 'aes256':
                cf = {'StdCF': {b'CFM': 'AESV3', b'AuthEvent': 'DocOpen',
                                 b'Length': 32}}
                stmf = 'StdCF'
                strf = 'StdCF'
            else:
                raise ValueError('R5/R6 sólo admite AES-256 o Identity')
            if clave_fichero is None:
                clave_fichero = os.urandom(32)
            clave_fichero = bytes(clave_fichero)
            if len(clave_fichero) != 32:
                raise ValueError('clave AES-256 de 32 bytes esperada')
            pw_u = procesar_contrasena_r5_6(contrasena_usuario, r)
            pw_o = procesar_contrasena_r5_6(contrasena_propietario, r)
            sal_uv = os.urandom(8)
            sal_uk = os.urandom(8)
            u = (hash_r6(pw_u, sal_uv, b'', r) + sal_uv + sal_uk)
            inter_u = hash_r6(pw_u, sal_uk, b'', r)
            ue = aes_cbc_cifrar(clave_fichero, inter_u, b'\x00' * 16,
                                relleno=False)
            sal_ov = os.urandom(8)
            sal_ok = os.urandom(8)
            o = (hash_r6(pw_o, sal_ov, u, r) + sal_ov + sal_ok)
            inter_o = hash_r6(pw_o, sal_ok, u, r)
            oe = aes_cbc_cifrar(clave_fichero, inter_o, b'\x00' * 16,
                                relleno=False)
            perms_plano = ((int(p) & 0xFFFFFFFF).to_bytes(4, 'little') +
                           b'\xff\xff\xff\xff' +
                           (b'T' if cifrar_metadatos else b'F') +
                           b'adb' + os.urandom(4))
            perms = aes_cbc_cifrar(perms_plano, clave_fichero,
                                   b'\x00' * 16, relleno=False)
            dic = {b'Filter': 'Standard', b'V': 5, b'R': r,
                   b'Length': 256, b'O': o, b'U': u, b'OE': oe,
                   b'UE': ue, b'P': int(p), b'Perms': perms, b'CF': cf,
                   b'StmF': stmf, b'StrF': strf}
            if not cifrar_metadatos:
                dic[b'EncryptMetadata'] = False
            dic = _normalizar_claves(dic)
            cif = cls(dic, id0=id0)
            cif._fijar_clave(clave_fichero, 'usuario')
            return cif, dic
        raise ValueError('revisión R inválida: %r' % (r,))


def _aes_cifrar_objeto(datos, clave):
    """Cifra un objeto AES de PDF: IV aleatorio + AES-CBC + PKCS#7."""
    iv = os.urandom(16)
    return iv + aes_cbc_cifrar_pdf(bytes(datos), clave, iv)


def _normalizar_claves(dic):
    """Pasa claves bytes (generadas por `crear`) a str para `CifradoEstandar`."""
    out = {}
    for k, v in dic.items():
        if isinstance(k, bytes):
            k = k.decode('latin-1')
        if isinstance(v, dict):
            v = _normalizar_claves(v)
        out[str(k)] = v
    return out


# ===========================================================================
# Interfaz / diseño Brainfuck
# ===========================================================================
_OPERACIONES_METODO = {
    'identity': (),
    'rc4': ('rc4',),
    'aes128': ('aes128_cbc_pkcs7',),
    'aes256': ('aes256_cbc_pkcs7',),
}
_OPERACIONES_DERIVACION = {
    2: ('md5', 'rc4'),                       # algoritmos 2, 3 y 4
    3: ('md5', 'md5_iter50', 'rc4'),
    4: ('md5', 'md5_iter50', 'rc4'),
    5: ('sha256', 'aes256_cbc_sin_relleno'),  # /U, /O, /UE, /OE
    6: ('sha256', 'sha384', 'sha512', 'aes128_cbc', 'aes256_cbc_sin_relleno'),
}


def operaciones_bf_para(cif):
    """Lista ordenada de primitivas BF que exigiría descifrar con `cif`.

    No emite código: describe el contrato.  Las operaciones de clave por
    objeto (MD5 de clave+NUM+GEN+sAlT) las consume `clave_objeto` antes del
    método del stream/cadena.
    """
    ops = []
    for op in _OPERACIONES_DERIVACION.get(cif.r, ()):
        if op not in ops:
            ops.append(op)
    if cif.metodo_streams != 'identity' or cif.metodo_cadenas != 'identity':
        for op in ('clave_objeto_md5',):
            if cif.r <= 4 and op not in ops:
                ops.append(op)
    for metodo in (cif.metodo_cadenas, cif.metodo_streams):
        for op in _OPERACIONES_METODO.get(metodo, ()):
            if op not in ops:
                ops.append(op)
    return ops


def emisores_bf_disponibles():
    """Mapa nombre_operacion -> emisor BF real de `cifrado_bf.py`."""
    try:
        import cifrado_bf as _cb
        return dict(_cb.EMISORES_BF)
    except Exception:
        return {}


def ruta_bf_recomendada(cif, emisores_disponibles=None):
    """'bf' si hay emisores para todas las operaciones; si no, 'python'.

    Con ``emisores_disponibles=None`` se usan los emisores reales de
    ``cifrado_bf.EMISORES_BF`` (R2, R3, R4 RC4 y R4 AESV2 tienen ruta BF
    completa; R5/R6 siguen en Python porque falta SHA-2 y AES-128-CBC de
    cifrado en BF).
    """
    if emisores_disponibles is None:
        disponibles = set(emisores_bf_disponibles())
    else:
        disponibles = set(emisores_disponibles)
    faltan = [op for op in operaciones_bf_para(cif) if op not in disponibles]
    return 'bf' if not faltan else 'python'


class InterfazCifradoBF:
    """Contrato claro para conectar el cifrado estándar al lector BF.

    El lector BF (`pdfparse.Parser` + `lector.py`) interpreta el PDF en
    tiempo de ejecución; emitir MD5/SHA-2/AES completos en BF es demasiado
    (miles de millones de operaciones y tablas enormes), así que esta clase
    separa:

      - `layout`: celdas del emisor/resolver donde vivirían `activo`,
        `metodo` (0 identity, 1 rc4, 2 aes128, 3 aes256), `num`, `gen`,
        `es_metadata`, `clave` (buffer contiguo), `src`, `dst`, `src_len`,
        `out_len`, `work` (mismo contrato que `filtros.py`);
      - `plan(cif)`: métodos y operaciones necesarias;
      - `registrar_emisor(nombre, fn)` y `emitir(b, operacion, **params)`:
        despacho enchufable; si falta el emisor, `NotImplementedError`
        clara y `ruta_bf_recomendada` indica 'python' (fallback).

    Contrato de cada emisor BF (firma `(b, **params)`): consume `src[0..N-1]`
    con `N = celda(src_len)`, escribe `dst` y `out_len`, usa `work` como
    zona de trabajo, y deja intacta la celda `clave` (longitud en bytes en
    `clave_len` si el emisor la necesita).  Operaciones:
      - 'rc4': clave/`clave_len`; cifra/descifra RC4 byte a byte (KSA+PRGA).
      - 'clave_objeto_md5': `clave`, `num`, `gen`, `aes` (añade 'sAlT'),
        salida de 16 bytes en `dst` (truncar a len(clave)+5).
      - 'md5' / 'md5_iter50': hash MD5 (iterado sobre n bytes para R3/R4).
      - 'sha256' / 'sha384' / 'sha512': hashes de R5/R6.
      - 'aes128_cbc' (sin relleno, para el bucle 2.B), 'aes256_cbc_sin_relleno'
        (/UE, /OE con IV cero) y 'aes128_cbc_pkcs7'/'aes256_cbc_pkcs7'
        (cadenas/streams: IV = primeros 16 bytes del objeto, quitar/añadir
        relleno PKCS#7).
    La parte ya resuelta en Python (autenticación de contraseña, derivación
    de clave y ruta de lectura) sirve de oráculo para los emisores BF; los
    emisores reales disponibles (cifrado_bf.EMISORES_BF: RC4/MD5/clave por
    objeto y AES-128/AES-256 CBC) se registran por defecto en __init__.  Para
    SHA-2 (R5/R6), AES-128-CBC cifrado o si falta un emisor,
    `ruta_bf_recomendada` deja 'python' (fallback limpio).
    """

    LAYOUT_DEFECTO = {
        'activo': 0, 'metodo': 0, 'num': 0, 'gen': 0, 'es_metadata': 0,
        'clave': 0, 'clave_len': 0, 'src': 0, 'dst': 0, 'src_len': 0,
        'out_len': 0, 'work': 0, 'aes': 0,
    }

    def __init__(self, cifrado=None, layout=None):
        self.cifrado = cifrado
        self.layout = dict(self.LAYOUT_DEFECTO)
        if layout:
            self.layout.update(layout)
        self._emisores = {}
        self.registrar_emisores_por_defecto()

    def registrar_emisores_por_defecto(self):
        """Registra los emisores BF reales disponibles (RC4/MD5/claves)."""
        for op, fn in emisores_bf_disponibles().items():
            self._emisores[op] = fn
        return self

    def registrar_emisores(self, emisores=None):
        """Registra un mapa {operacion: emisor}; None usa los reales."""
        mapa = emisores_bf_disponibles() if emisores is None else dict(emisores)
        for op, fn in mapa.items():
            self.registrar_emisor(op, fn)
        return self

    def crear_runtime_bf(self, work=None):
        """Instancia `CifradoRuntimeBF` (auth/objetos R2-R4 RC4 o AES-128)."""
        import cifrado_bf as _cb
        if self.cifrado is None:
            raise ValueError('InterfazCifradoBF sin cifrado')
        w = _cb.CIFRADO_BF_BASE if work is None else int(work)
        return _cb.CifradoRuntimeBF(self.cifrado, work=w)

    def plan(self, cifrado=None):
        cif = cifrado if cifrado is not None else self.cifrado
        if cif is None:
            return {'metodos': [], 'operaciones': [],
                    'ruta_recomendada': 'python'}
        ops = operaciones_bf_para(cif)
        return {
            'v': cif.v, 'r': cif.r,
            'metodo_cadenas': cif.metodo_cadenas,
            'metodo_streams': cif.metodo_streams,
            'operaciones': ops,
            'ruta_recomendada': ruta_bf_recomendada(cif, self._emisores),
            'layout': dict(self.layout),
        }

    def registrar_emisor(self, operacion, funcion):
        if not callable(funcion):
            raise TypeError('el emisor debe ser invocable')
        self._emisores[str(operacion)] = funcion

    def emisores(self):
        return tuple(sorted(self._emisores))

    def tiene_emisor(self, operacion):
        return str(operacion) in self._emisores

    def emitir(self, b, operacion, **params):
        """Despacha la emisión BF de `operacion` con parámetros del layout."""
        operacion = str(operacion)
        if operacion not in self._emisores:
            raise NotImplementedError(
                'no hay emisor BF registrado para %r; use la ruta Python '
                '(ruta_bf_recomendada=%r)' % (
                    operacion, ruta_bf_recomendada(
                        self.cifrado, self._emisores)
                    if self.cifrado is not None else 'python'))
        datos = dict(self.layout)
        datos.update(params)
        return self._emisores[operacion](b, **datos)
