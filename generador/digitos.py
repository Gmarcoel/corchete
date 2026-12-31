"""Aritmética decimal por dígitos en Brainfuck puro para geometría y punto fijo.

Cada número ocupa `d + 1` celdas consecutivas a partir de `addr`:

    addr            signo (0 no negativo, 1 negativo; el cero siempre tiene signo 0)
    addr + 1        dígito de peso 10^-f (el menos significativo)
    addr + 2        dígito de peso 10^(1-f)
    ...
    addr + d        dígito de peso 10^(d-1-f)

Los dígitos están siempre normalizados en 0..9 y van en little-endian. La
representación es de signo y magnitud: el valor es

    signo * sum(digito[i] * 10^(i - f), i = 0 .. d-1)

Con `d = 10` y `f = 2` (valores por defecto) el rango es
+-99 999 999,99 con resolución de 0,01, el formato recomendado para geometría
en el informe de aritmética. Las operaciones no dependen de la magnitud del
valor: cada dígito cuesta un número acotado de vueltas de bucle BF (los
bucles de copia lineal que emite bfasm los pliega bf2c a asignaciones C O(1)).

Todas las macros de este módulo usan solo las ocho órdenes de Brainfuck, se
emiten sobre una instancia de `bfasm.BF` con celdas de 64 bits sin signo y
respetan las celdas globales SCRATCH (0) y SCRATCH2 (1) de bfasm, que deben
valer 0 entre macros. Cada operación recibe una zona de trabajo `work` de al
menos `CELDAS_TRABAJO` celdas, distinta de los operandos y resultados: debe
estar a cero al entrar y la operación la deja a cero al salir. Los operandos
`a` y `c` se conservan salvo que se indique lo contrario; `dest` debe ser
distinto de ellos y no solaparse con sus tiras.

API pública (todas las funciones devuelven None y emiten BF en `b`):

Construcción, lectura y utilidades Python:
    a_celdas(valor, d, f)         valor Python -> (signo, [dígitos])
    de_celdas(signo, digitos, f)  (signo, [dígitos]) -> Decimal
    poner(b, addr, valor, d, f)   escribe un valor en tiempo de construcción
    volcar(b, addr, d)            emite BF que saca signo y d dígitos crudos
    decodificar(datos, d, f)      bytes de volcar() -> Decimal
    span(d)                       celdas que ocupa un valor (d + 1)

Aritmética con signo:
    copiar(b, src, dest, work, d)
    negar(b, src, dest, work, d)
    normalizar_signo(b, addr, work, d)
    es_cero(b, a, out, work, d)
    sumar(b, a, c, dest, work, d)
    restar(b, a, c, dest, work, d)
    comparar(b, a, c, menor, mayor, work, d)
    multiplicar_entero(b, a, k, dest, work, d)
    dividir_entero(b, a, k, dest, work, resto=None, d)
    desplazar_decimal(b, a, p, dest, work, d)
    multiplicar(b, a, c, dest, work, d, f)   # producto con redondeo truncado a f decimales
    de_entero(b, num, dest, work, d, f)      # celda entera -> tira con valor num
    de_magnitud(b, num, dest, work, d)       # celda entera -> tira con magnitud num

Aritmética de magnitudes sin signo:
    sumar_magnitud(b, a, c, dest, work, d)
    restar_magnitud(b, grande, pequeno, dest, work, d)
    comparar_magnitud(b, a, c, menor, mayor, work, d)

Parser decimal y conversiones:
    acumular_digito_entero(b, addr, digito, work, d, f)
    acumular_digito_fraccion(b, addr, digito, k, work, d, f)
    aplicar_signo(b, addr, signo, work, d)
    a_entero(b, a, signo, magnitud, work, d, f, modo)
    a_pixel(b, a, signo, magnitud, work, d, f)

Ayuda para plegar bucles multiply-add en bf2c:
    suma_repetida(b, cnt, dst, src, tmp)
    producto_digito(b, a, c, salida, work)

Semántica de desbordamiento: las sumas de magnitudes, los productos por
constante, los desplazamientos a la izquierda y la acumulación del parser
saturan a la magnitud máxima 10^d - 1 conservando el signo si el resultado no
es cero. La resta de magnitudes no puede desbordar si `grande >= pequeno`.
La división entera trunca hacia cero (cociente con signo y resto con el signo
del dividendo), de modo que a = cociente * k + resto.

`multiplicar_entero` y `dividir_entero` aceptan una constante entera `k`
conocida en tiempo de construcción; su coste en vueltas es acotado respecto
al valor de los operandos, pero crece linealmente con |k| (salvo las
potencias de 10, que son desplazamientos de dígitos sin vueltas). Para
constantes grandes conviene usar `desplazar_decimal` o descomponer k.

El parser puede construir un número directamente en una tira con
`acumular_digito_entero` para cada cifra entera y `acumular_digito_fraccion`
para las cifras tras el punto; después fija el signo con `aplicar_signo` o
normaliza el cero con `normalizar_signo`. `a_pixel` convierte la tira fija a
píxel con el mismo muestreo central que `row_of_fixed` del lector actual.
"""

import indice
from decimal import Decimal, ROUND_HALF_UP

BASE = 10
DIGITOS = 10
FRACC = 2
CELDAS_TRABAJO = 48

_W_BASE = 0
_W_K = 1
_W_CARRY = 2
_W_BORROW = 3
_W_T = 4
_W_U = 5
_W_TMP = 6
_W_SCR = 7
_W_CNT = 8
_W_DEC = 9
_W_MEN = 10
_W_MAY = 11
_W_F0 = 12
_W_F1 = 13
_W_F2 = 14
_W_F3 = 15
_W_F4 = 16
_W_F5 = 17
_W_F6 = 18
_W_F7 = 19
_W_F8 = 20
_W_F9 = 21
_W_F10 = 22
_W_F11 = 23
_W_CTL0 = 24
_W_CTL1 = 25
_W_CTL2 = 26
_W_CTL3 = 27
_W_S0 = 28
_W_S1 = 29
_W_S2 = 30
_W_S3 = 31
_W_NEGC = 32
_W_T2 = 33
_W_T3 = 34
_W_T4 = 35
_W_T5 = 36
_W_T6 = 37
_W_T7 = 38
_W_T8 = 39
_W_T9 = 40
_W_T10 = 41
_W_T11 = 42
_W_EXTRA0 = 43
_W_EXTRA1 = 44
_W_EXTRA2 = 45
_W_EXTRA3 = 46
_W_EXTRA4 = 47


def span(d=DIGITOS):
    """Devuelve las celdas que ocupa un valor: signo más d dígitos."""
    return d + 1


def _limpiar_work(b, work):
    for i in range(CELDAS_TRABAJO):
        b.clear(work + i)


def _preparar(b, work):
    b.set(work + _W_BASE, BASE)


def _cp(b, src, dst, work):
    b.clear(work + _W_TMP)
    b.copy(src, dst, work + _W_TMP)


def _lt(b, a, c, out, work):
    for off in (_W_T, _W_U, _W_TMP, _W_SCR):
        b.clear(work + off)
    b.lt(a, c, out, work + _W_T, work + _W_U, work + _W_TMP,
         scratch=work + _W_SCR)


def _not01(b, a, out, work):
    for off in (_W_TMP, _W_SCR):
        b.clear(work + off)
    b.not_(a, out, work + _W_TMP, scratch=work + _W_SCR)


def _eq(b, celda, valor, out, work):
    b.clear(work + _W_T)
    b.clear(work + _W_U)
    b.eq_char(celda, valor, out, work + _W_T, work + _W_U)


def _is_zero_celda(b, celda, out, work):
    for off in (_W_TMP, _W_SCR):
        b.clear(work + off)
    b.is_zero(celda, out, work + _W_TMP, scratch=work + _W_SCR)


def _if_zero(b, cond, body, work):
    ctl = work + _W_CTL0
    _not01(b, cond, ctl, work)
    b.if_(ctl, body)


def _if_nonzero(b, cond, body, work):
    ctl = work + _W_CTL1
    b.clear(ctl)
    _cp(b, cond, ctl, work)
    b.if_(ctl, body)


def _resta_celda(b, dst, src, work):
    tmp = work + _W_TMP
    scr = work + _W_SCR
    b.clear(tmp)
    b.clear(scr)
    b.copy(src, tmp, scr)
    b.while_(tmp, lambda: (b.sub(dst, 1), b.sub(tmp, 1)))


def _suma_escalada(b, src, dst, factor, tmp):
    assert 0 <= factor <= 2000, factor
    assert src != dst and tmp != src and tmp != dst
    b.at(src)
    b.emit('[')
    b.emit('-')
    b.at(dst)
    if factor:
        b.emit('+' * factor)
    b.at(tmp)
    b.emit('+')
    b.at(src)
    b.emit(']')
    b.at(tmp)
    b.emit('[')
    b.emit('-')
    b.at(src)
    b.emit('+')
    b.at(tmp)
    b.emit(']')


def _saturar(b, addr, d):
    for i in range(d):
        b.set(addr + 1 + i, 9)


def a_celdas(valor, d=DIGITOS, f=FRACC):
    """Convierte un valor Python a (signo, lista de d dígitos little-endian).

    Acepta enteros, cadenas decimales, Decimal o float (se toma str(valor)).
    Redondea a f decimales con medio alejándose de cero y satura la magnitud
    a 10^d - 1. El cero resultante tiene signo 0.
    """
    assert 0 <= f <= d, (f, d)
    if isinstance(valor, Decimal):
        dec = valor
    elif isinstance(valor, float):
        dec = Decimal(str(valor))
    else:
        dec = Decimal(valor)
    negativo = dec < 0
    magnitud = abs(dec)
    escalado = (magnitud * (Decimal(10) ** f)).quantize(
        Decimal(1), rounding=ROUND_HALF_UP)
    unidades = int(escalado)
    tope = 10 ** d - 1
    if unidades > tope:
        unidades = tope
    digitos = []
    for _ in range(d):
        digitos.append(unidades % 10)
        unidades //= 10
    signo = 1 if negativo and any(digitos) else 0
    return signo, digitos


def de_celdas(signo, digitos, f=FRACC):
    """Convierte (signo, secuencia de dígitos little-endian) a Decimal."""
    valor = Decimal(0)
    for i in range(len(digitos) - 1, -1, -1):
        valor = valor * 10 + int(digitos[i])
    valor = valor / (Decimal(10) ** f)
    if signo and valor != 0:
        valor = -valor
    return valor


def poner(b, addr, valor, d=DIGITOS, f=FRACC):
    """Escribe en tiempo de construcción un valor Python en la tira `addr`."""
    signo, digitos = a_celdas(valor, d, f)
    b.set(addr, signo)
    for i, dig in enumerate(digitos):
        b.set(addr + 1 + i, dig)


def volcar(b, addr, d=DIGITOS):
    """Emite BF que escribe signo y d dígitos crudos (un byte cada uno)."""
    for i in range(d + 1):
        b.out_cell(addr + i)


def decodificar(datos, d=DIGITOS, f=FRACC):
    """Interpreta los bytes crudos producidos por volcar() como Decimal."""
    if len(datos) != d + 1:
        raise ValueError('se esperaban %d bytes y hay %d' % (d + 1, len(datos)))
    signo = datos[0]
    if signo not in (0, 1):
        raise ValueError('signo inválido: %d' % signo)
    digitos = list(datos[1:])
    for dig in digitos:
        if dig > 9:
            raise ValueError('dígito inválido: %d' % dig)
    return de_celdas(signo, digitos, f)


def _normalizar_cero(b, addr, d, work):
    s = work + _W_S0
    b.clear(s)
    for i in range(d):
        _cp(b, addr + 1 + i, s, work)
    eq = work + _W_F0
    _is_zero_celda(b, s, eq, work)
    _if_nonzero(b, eq, lambda: b.clear(addr), work)
    b.clear(eq)
    b.clear(s)


def normalizar_signo(b, addr, work, d=DIGITOS):
    """Pone el signo a 0 si todos los dígitos de la magnitud son cero."""
    _normalizar_cero(b, addr, d, work)
    _limpiar_work(b, work)


def copiar(b, src, dest, work, d=DIGITOS):
    """dest = src (signo y d dígitos)."""
    for i in range(span(d)):
        b.clear(dest + i)
    _cp(b, src, dest, work)
    for i in range(d):
        _cp(b, src + 1 + i, dest + 1 + i, work)
    b.clear(work + _W_TMP)


def negar(b, src, dest, work, d=DIGITOS):
    """dest = -src."""
    for i in range(span(d)):
        b.clear(dest + i)
    tmp = work + _W_F0
    b.clear(tmp)
    _cp(b, src, tmp, work)
    b.set(dest, 1)
    b.if_(tmp, lambda: b.clear(dest))
    for i in range(d):
        _cp(b, src + 1 + i, dest + 1 + i, work)
    _normalizar_cero(b, dest, d, work)
    b.clear(work + _W_TMP)


def es_cero(b, a, out, work, d=DIGITOS):
    """out = 1 si el valor a es cero, si no 0."""
    s = work + _W_S0
    b.clear(s)
    for i in range(d):
        _cp(b, a + 1 + i, s, work)
    _is_zero_celda(b, s, out, work)
    b.clear(s)


def _cmp_mag(b, a, c, menor, mayor, d, work):
    b.clear(menor)
    b.clear(mayor)
    dec = work + _W_DEC
    b.clear(dec)
    for i in range(d - 1, -1, -1):
        def cuerpo(i=i):
            flt = work + _W_F0
            fgt = work + _W_F1
            _lt(b, a + 1 + i, c + 1 + i, flt, work)
            _lt(b, c + 1 + i, a + 1 + i, fgt, work)

            def pon_menor():
                b.set(menor, 1)
                b.set(dec, 1)

            def pon_mayor():
                b.set(mayor, 1)
                b.set(dec, 1)

            b.if_(flt, pon_menor)
            b.if_(fgt, pon_mayor)
            b.clear(flt)
            b.clear(fgt)
        _if_zero(b, dec, cuerpo, work)
    b.clear(dec)


def comparar_magnitud(b, a, c, menor, mayor, work, d=DIGITOS):
    """Compara |a| y |c|: menor=1 si |a|<|c|, mayor=1 si |a|>|c|.

    Si ambas banderas quedan a 0 las magnitudes son iguales. Conserva a y c.
    """
    _preparar(b, work)
    _cmp_mag(b, a, c, menor, mayor, d, work)
    _limpiar_work(b, work)


def comparar(b, a, c, menor, mayor, work, d=DIGITOS):
    """Compara dos valores con signo: menor=1 si a<c, mayor=1 si a>c.

    Si ambas banderas quedan a 0 los valores son iguales. Conserva a y c.
    """
    _preparar(b, work)
    b.clear(menor)
    b.clear(mayor)
    suma_s = work + _W_S0
    diff = work + _W_S1
    b.clear(suma_s)
    _cp(b, a, suma_s, work)
    _cp(b, c, suma_s, work)
    _eq(b, suma_s, 1, diff, work)

    def caso_distinto():
        def es_neg_a():
            b.set(menor, 1)
        def es_pos_a():
            b.set(mayor, 1)
        _if_nonzero(b, a, es_neg_a, work)
        _if_zero(b, a, es_pos_a, work)

    def caso_igual():
        wmen = work + _W_MEN
        wmay = work + _W_MAY
        _cmp_mag(b, a, c, wmen, wmay, d, work)

        def negativo():
            _cp(b, wmay, menor, work)
            _cp(b, wmen, mayor, work)

        def positivo():
            _cp(b, wmen, menor, work)
            _cp(b, wmay, mayor, work)

        _if_nonzero(b, a, negativo, work)
        _if_zero(b, a, positivo, work)
        b.clear(wmen)
        b.clear(wmay)

    _if_nonzero(b, diff, caso_distinto, work)
    _if_zero(b, diff, caso_igual, work)
    b.clear(suma_s)
    b.clear(diff)
    _limpiar_work(b, work)


def _sumar_mag(b, a, c, dest, d, work):
    for i in range(d):
        b.clear(dest + 1 + i)
    carry = work + _W_CARRY
    base = work + _W_BASE
    b.clear(carry)
    for i in range(d):
        di = dest + 1 + i
        _cp(b, a + 1 + i, di, work)
        _cp(b, c + 1 + i, di, work)
        _cp(b, carry, di, work)
        b.clear(carry)
        _lt(b, di, base, work + _W_F0, work)

        def ge(di=di):
            b.sub(di, 10)
            b.set(carry, 1)

        _if_zero(b, work + _W_F0, ge, work)
        b.clear(work + _W_F0)

    def sat():
        _saturar(b, dest, d)
    _if_nonzero(b, carry, sat, work)
    b.clear(carry)


def sumar_magnitud(b, a, c, dest, work, d=DIGITOS):
    """dest = |a| + |c| con saturación a 10^d-1. No toca el signo de dest."""
    _preparar(b, work)
    _sumar_mag(b, a, c, dest, d, work)
    _limpiar_work(b, work)


def _restar_mag(b, grande, pequeno, dest, d, work):
    for i in range(d):
        b.clear(dest + 1 + i)
    borrow = work + _W_BORROW
    base = work + _W_BASE
    b.clear(borrow)
    for i in range(d):
        di = dest + 1 + i
        _cp(b, grande + 1 + i, di, work)
        b.add(di, 10)
        _resta_celda(b, di, pequeno + 1 + i, work)
        _resta_celda(b, di, borrow, work)
        _lt(b, di, base, work + _W_F0, work)
        b.clear(borrow)

        def pon_borrow():
            b.set(borrow, 1)

        def quita_diez(di=di):
            b.sub(di, 10)

        _if_nonzero(b, work + _W_F0, pon_borrow, work)
        _if_zero(b, work + _W_F0, quita_diez, work)
        b.clear(work + _W_F0)
    b.clear(borrow)


def restar_magnitud(b, grande, pequeno, dest, work, d=DIGITOS):
    """dest = |grande| - |pequeno|; exige |grande| >= |pequeno|."""
    _preparar(b, work)
    _restar_mag(b, grande, pequeno, dest, d, work)
    _limpiar_work(b, work)


def _signo_con_neg(b, a, negado, dest, work):
    sign_a = work + _W_F2
    _cp(b, a, sign_a, work)
    if negado:
        _not01(b, sign_a, work + _W_F3, work)
        _cp(b, work + _W_F3, dest, work)
    else:
        _cp(b, sign_a, dest, work)
    b.clear(sign_a)


def _sumar_con_signos(b, a, sa, c, sc, dest, d, work):
    suma_s = work + _W_S0
    diff = work + _W_S1
    for i in range(span(d)):
        b.clear(dest + i)
    b.clear(suma_s)
    _cp(b, sa, suma_s, work)
    _cp(b, sc, suma_s, work)
    _eq(b, suma_s, 1, diff, work)

    def distinto():
        wmen = work + _W_MEN
        wmay = work + _W_MAY
        _cmp_mag(b, a, c, wmen, wmay, d, work)

        def gana_c():
            _restar_mag(b, c, a, dest, d, work)
            _cp(b, sc, dest, work)

        def gana_a():
            _restar_mag(b, a, c, dest, d, work)
            _cp(b, sa, dest, work)

        _if_nonzero(b, wmen, gana_c, work)
        _if_nonzero(b, wmay, gana_a, work)
        b.clear(wmen)
        b.clear(wmay)

    def mismo():
        _sumar_mag(b, a, c, dest, d, work)
        _cp(b, sa, dest, work)

    _if_nonzero(b, diff, distinto, work)
    _if_zero(b, diff, mismo, work)
    _normalizar_cero(b, dest, d, work)
    b.clear(suma_s)
    b.clear(diff)


def sumar(b, a, c, dest, work, d=DIGITOS):
    """dest = a + c con signo y magnitud; satura si la magnitud desborda.

    Conserva a y c. dest debe ser distinto de ambos.
    """
    _preparar(b, work)
    _sumar_con_signos(b, a, a, c, c, dest, d, work)
    _limpiar_work(b, work)


def restar(b, a, c, dest, work, d=DIGITOS):
    """dest = a - c con signo y magnitud; conserva a y c."""
    _preparar(b, work)
    negc = work + _W_NEGC
    tmp = work + _W_F5
    b.set(negc, 1)
    b.clear(tmp)
    _cp(b, c, tmp, work)
    b.if_(tmp, lambda: b.clear(negc))
    _sumar_con_signos(b, a, a, c, negc, dest, d, work)
    b.clear(negc)
    _limpiar_work(b, work)


def _es_potencia10(k):
    if k <= 0:
        return None
    p = 0
    while k % 10 == 0:
        k //= 10
        p += 1
    if k == 1:
        return p
    return None


def _desplazar_mag_izq(b, a, p, dest, d, work):
    for i in range(d):
        b.clear(dest + 1 + i)
    if p == 0:
        for i in range(d):
            _cp(b, a + 1 + i, dest + 1 + i, work)
        return
    flag = work + _W_F0
    b.clear(flag)
    if p >= d:
        for i in range(d):
            _cp(b, a + 1 + i, flag, work)
    else:
        for i in range(d - p, d):
            _cp(b, a + 1 + i, flag, work)
        for i in range(d - p):
            _cp(b, a + 1 + i, dest + 1 + i + p, work)

    def sat():
        _saturar(b, dest, d)
    _if_nonzero(b, flag, sat, work)
    b.clear(flag)


def desplazar_decimal(b, a, p, dest, work, d=DIGITOS):
    """dest = a * 10^p (magnitud), truncando si p<0 y saturando si p>0.

    Multiplicar por una potencia de 10 es mover posiciones de dígito sin
    vueltas de bucle; dividir por ella descarta los dígitos bajos (truncando
    la magnitud hacia cero). Conserva a; dest debe ser distinto de a.
    """
    assert isinstance(p, int), p
    _preparar(b, work)
    for i in range(span(d)):
        b.clear(dest + i)
    if p >= 0:
        _desplazar_mag_izq(b, a, p, dest, d, work)
    else:
        q = -p
        for i in range(d):
            b.clear(dest + 1 + i)
        if q < d:
            for i in range(d - q):
                _cp(b, a + 1 + i + q, dest + 1 + i, work)
    _cp(b, a, dest, work)
    _normalizar_cero(b, dest, d, work)
    _limpiar_work(b, work)


def _producto_digito_constante(b, digito, factor_cell, out, work):
    b.clear(out)
    cnt = work + _W_CNT
    b.clear(cnt)
    _cp(b, digito, cnt, work)

    def cuerpo():
        _cp(b, factor_cell, out, work)
        b.sub(cnt, 1)

    b.while_(cnt, cuerpo)
    b.clear(cnt)


def multiplicar_entero(b, a, k, dest, work, d=DIGITOS):
    """dest = a * k, con k entero conocido en tiempo de construcción.

    k puede ser positivo, negativo o cero. Si |k| es una potencia de 10 la
    operación es un desplazamiento de dígitos sin vueltas de bucle. En otro
    caso cada dígito se multiplica con un bucle acotado (<= 9 vueltas) y se
    reduce en base 10 con restas de 10; satura si desborda la tira.
    """
    assert isinstance(k, int), k
    _preparar(b, work)
    for i in range(span(d)):
        b.clear(dest + i)
    if k == 0:
        _limpiar_work(b, work)
        return
    factor = abs(k)
    neg_k = k < 0
    p10 = _es_potencia10(factor)
    if p10 is not None:
        _desplazar_mag_izq(b, a, p10, dest, d, work)
        _signo_con_neg(b, a, neg_k, dest, work)
        _normalizar_cero(b, dest, d, work)
        _limpiar_work(b, work)
        return
    factor_cell = work + _W_K
    b.set(factor_cell, factor)
    carry = work + _W_CARRY
    t = work + _W_T2
    base = work + _W_BASE
    loopflag = work + _W_F0
    b.clear(carry)
    for i in range(d):
        di = dest + 1 + i
        b.clear(t)
        _producto_digito_constante(b, a + 1 + i, factor_cell, t, work)
        _cp(b, carry, t, work)
        b.clear(carry)
        b.set(loopflag, 1)

        def divide_diez():
            b.clear(loopflag)
            _lt(b, t, base, work + _W_F1, work)

            def ge():
                b.sub(t, 10)
                b.add(carry, 1)
                b.set(loopflag, 1)

            _if_zero(b, work + _W_F1, ge, work)
            b.clear(work + _W_F1)

        b.while_(loopflag, divide_diez)
        _cp(b, t, di, work)
        b.clear(t)

    def sat():
        _saturar(b, dest, d)
    _if_nonzero(b, carry, sat, work)
    b.clear(carry)
    _signo_con_neg(b, a, neg_k, dest, work)
    _normalizar_cero(b, dest, d, work)
    _limpiar_work(b, work)


def _numero_a_tira(b, num, dest, d, work):
    for i in range(d):
        b.clear(dest + 1 + i)
    t = work + _W_T2
    q = work + _W_T3
    base = work + _W_BASE
    flag = work + _W_F0
    b.clear(t)
    _cp(b, num, t, work)
    for i in range(d):
        b.clear(q)
        b.set(flag, 1)

        def paso():
            b.clear(flag)
            _lt(b, t, base, work + _W_F1, work)

            def ge():
                b.sub(t, 10)
                b.add(q, 1)
                b.set(flag, 1)

            _if_zero(b, work + _W_F1, ge, work)
            b.clear(work + _W_F1)

        b.while_(flag, paso)
        _cp(b, t, dest + 1 + i, work)
        b.clear(t)
        _cp(b, q, t, work)
        b.clear(q)
    b.clear(t)
    b.clear(q)
    b.clear(flag)


def dividir_entero(b, a, k, dest, work, resto=None, d=DIGITOS):
    """dest = a // k truncando hacia cero; resto opcional = a % k con signo de a.

    k es un entero no nulo conocido en tiempo de construcción. El cociente
    recibe el signo de a xor el de k; el resto tiene el signo de a. Si |k| es
    una potencia de 10 la división es un corte de dígitos sin vueltas.
    """
    assert isinstance(k, int) and k != 0, k
    divisor = abs(k)
    neg_k = k < 0
    p10 = _es_potencia10(divisor)
    _preparar(b, work)
    for i in range(span(d)):
        b.clear(dest + i)
    if resto is not None:
        for i in range(span(d)):
            b.clear(resto + i)
    if p10 is not None:
        q = p10
        if p10 == 0:
            for i in range(d):
                _cp(b, a + 1 + i, dest + 1 + i, work)
        elif q < d:
            for i in range(d - q):
                _cp(b, a + 1 + i + q, dest + 1 + i, work)
            if resto is not None:
                for i in range(q):
                    _cp(b, a + 1 + i, resto + 1 + i, work)
        else:
            if resto is not None:
                for i in range(d):
                    _cp(b, a + 1 + i, resto + 1 + i, work)
        sign_a = work + _W_F2
        _cp(b, a, sign_a, work)
        if neg_k:
            _not01(b, sign_a, work + _W_F3, work)
            _cp(b, work + _W_F3, dest, work)
        else:
            _cp(b, sign_a, dest, work)
        _normalizar_cero(b, dest, d, work)
        if resto is not None:
            _cp(b, sign_a, resto, work)
            _normalizar_cero(b, resto, d, work)
        b.clear(sign_a)
        _limpiar_work(b, work)
        return
    divcell = work + _W_K
    rem = work + _W_T3
    t = work + _W_T2
    qd = work + _W_S2
    loopflag = work + _W_F0
    b.set(divcell, divisor)
    b.clear(rem)
    for i in range(d - 1, -1, -1):
        b.clear(t)
        _suma_escalada(b, rem, t, 10, work + _W_TMP)
        _cp(b, a + 1 + i, t, work)
        b.clear(qd)
        b.set(loopflag, 1)

        def paso():
            b.clear(loopflag)
            _lt(b, t, divcell, work + _W_F1, work)

            def ge():
                _resta_celda(b, t, divcell, work)
                b.add(qd, 1)
                b.set(loopflag, 1)

            _if_zero(b, work + _W_F1, ge, work)
            b.clear(work + _W_F1)

        b.while_(loopflag, paso)
        _cp(b, qd, dest + 1 + i, work)
        b.clear(qd)
        b.clear(rem)
        _cp(b, t, rem, work)
        b.clear(t)
    sign_a = work + _W_F2
    _cp(b, a, sign_a, work)
    if neg_k:
        _not01(b, sign_a, work + _W_F3, work)
        _cp(b, work + _W_F3, dest, work)
    else:
        _cp(b, sign_a, dest, work)
    _normalizar_cero(b, dest, d, work)
    if resto is not None:
        _numero_a_tira(b, rem, resto, d, work)
        _cp(b, sign_a, resto, work)
        _normalizar_cero(b, resto, d, work)
    b.clear(rem)
    b.clear(sign_a)
    _limpiar_work(b, work)


# ---------------------------------------------------------------------------
# Multiplicación general decimal, conversión desde celdas y utilidades de
# geometría. Las funciones siguientes necesitan una zona de trabajo ampliada:
# `work` debe tener al menos 48 + 2*d celdas (para d=12, 72 celdas), todas a
# cero al entrar. Las celdas 48..48+2*d-1 se usan como acumulador crudo en
# `multiplicar`. El resto de funciones conservan la convención de 48 celdas.
# ---------------------------------------------------------------------------

CELDAS_TRABAJO_MUL = 48 + 2 * DIGITOS


def multiplicar(b, a, c, dest, work, d=DIGITOS, f=FRACC):
    """dest = trunc(a * c * 10^-f) con signo y magnitud, en la escala de a y c.

    Si a y c representan A/10^f y C/10^f, el producto bruto es A*C y el
    resultado guarda sus dígitos a partir de la posición f (truncando hacia
    cero). Satura a 10^d-1 si el producto no cabe. Conserva a y c; dest debe
    ser distinto de ambos. `work` necesita 48 + 2*d celdas (ver
    CELDAS_TRABAJO_MUL), todas a cero; la operación las deja a cero.
    """
    assert 0 <= f <= d
    _preparar(b, work)
    for i in range(span(d)):
        b.clear(dest + i)
    raw = work + 48
    for k in range(2 * d):
        b.clear(raw + k)

    cnt = work + _W_CNT
    tmp = work + _W_TMP
    carry = work + _W_CARRY
    base = work + _W_BASE
    less = work + _W_F0
    flag = work + _W_F1

    # Producto escuela en crudo: R[i+j] += A[i] * C[j], sin llevar todavía.
    for j in range(d):
        b.clear(cnt)
        _cp(b, c + 1 + j, cnt, work)

        def cuerpo_j(j=j):
            for i in range(d):
                b.clear(tmp)
                b.copy(a + 1 + i, raw + i + j, tmp)
            b.sub(cnt, 1)

        b.while_(cnt, cuerpo_j)
        b.clear(cnt)

    # Normalización en cascada en base 10.
    b.clear(carry)
    for k in range(2 * d - 1):
        _cp(b, carry, raw + k, work)
        b.clear(carry)
        b.set(flag, 1)

        def reduce_k(k=k):
            b.clear(flag)
            _lt(b, raw + k, base, less, work)

            def ge():
                b.sub(raw + k, 10)
                b.add(carry, 1)
                b.set(flag, 1)

            _if_zero(b, less, ge, work)

        b.while_(flag, reduce_k)

    # El acarreo final es el dígito más significativo (0..9).
    b.clear(raw + 2 * d - 1)
    _cp(b, carry, raw + 2 * d - 1, work)
    b.clear(carry)

    # Selección de los d dígitos de peso f..d-1 y detección de saturación.
    for i in range(d):
        src = f + i
        if src < 2 * d:
            _cp(b, raw + src, dest + 1 + i, work)
        else:
            b.clear(dest + 1 + i)

    sat = work + _W_F3
    b.clear(sat)
    for k in range(f + d, 2 * d):
        _cp(b, raw + k, sat, work)

    def saturar():
        _saturar(b, dest, d)

    _if_nonzero(b, sat, saturar, work)
    b.clear(sat)

    # Signo = xor de signos; la normalización pone a 0 el signo del cero.
    suma = work + _W_S1
    diff = work + _W_F2
    b.clear(suma)
    _cp(b, a, suma, work)
    _cp(b, c, suma, work)
    b.clear(diff)
    _eq(b, suma, 1, diff, work)
    b.clear(dest)
    _cp(b, diff, dest, work)
    b.clear(suma)
    b.clear(diff)
    _normalizar_cero(b, dest, d, work)

    for k in range(2 * d):
        b.clear(raw + k)
    _limpiar_work(b, work)


def _numero_a_tira_desde(b, num, dest, inicio, d, work):
    """Escribe los dígitos de `num` en dest+1+inicio..dest+d (base 10)."""
    _preparar(b, work)
    for i in range(span(d)):
        b.clear(dest + i)
    t = work + _W_T2
    q = work + _W_T3
    base = work + _W_BASE
    flag = work + _W_F0
    less = work + _W_F1
    ceros = [work + k for k in range(_W_F2, _W_F9)]
    for x in ceros:
        b.clear(x)
    b.clear(less)
    b.clear(t)
    _cp(b, num, t, work)
    for idx in range(inicio, d):
        # q = t // 10 y t = el resto
        b.clear(flag)
        indice.div_u(b, b._ancla_arit({t, base, q, less, *ceros}, flag),
                     t, base, q, ceros)
        for _ in range(10):
            _cp(b, q, less, work)
        b.clear(work + _W_TMP)
        b.clear(work + _W_SCR)
        b.sub_cell(t, less, work + _W_TMP, work + _W_SCR)
        b.clear(less)
        _cp(b, t, dest + 1 + idx, work)
        b.clear(t)
        _cp(b, q, t, work)
        b.clear(q)
    # Si quedan dígitos altos, el valor no cabe en la tira: saturar.
    surest = work + _W_F2
    _is_zero_celda(b, t, surest, work)

    def saturar():
        _saturar(b, dest, d)

    _if_zero(b, surest, saturar, work)
    b.clear(surest)
    b.clear(t)
    b.clear(q)
    b.clear(flag)
    b.clear(less)
    _limpiar_work(b, work)


def de_entero(b, num, dest, work, d=DIGITOS, f=FRACC):
    """Convierte la celda entera sin signo `num` a tira con valor num.

    Los dígitos decimales de `num` se colocan a partir del índice f, de modo
    que la tira resultante representa exactamente el entero num con f cifras
    fraccionarias a cero. Saturar si no cabe. Deja el signo a 0.
    """
    _numero_a_tira_desde(b, num, dest, f, d, work)


def de_magnitud(b, num, dest, work, d=DIGITOS):
    """Convierte la celda entera sin signo `num` a tira de magnitud `num`.

    Los dígitos se colocan desde el índice 0: el valor representado es
    num / 10^f. Es la inversa de extraer la magnitud con a_entero(..., f=0).
    Deja el signo a 0.
    """
    _numero_a_tira_desde(b, num, dest, 0, d, work)


def acumular_digito_entero(b, addr, digito, work, d=DIGITOS, f=FRACC):
    """addr = addr * 10 + digito en una tira de punto fijo (parte entera).

    Inserta `digito` (celda con valor 0..9) en la posición de las unidades
    (peso 10^0, índice f) tras desplazar la tira un dígito decimal. Es la
    operación del parser para cada cifra anterior al punto decimal. Satura si
    se descarta un dígito alto distinto de cero. No toca el signo.
    """
    assert 0 <= f <= d, (f, d)
    flag = work + _W_F0
    b.clear(flag)
    tope = addr + 1 + d - 1
    _cp(b, tope, flag, work)
    for i in range(d - 1, 0, -1):
        dst = addr + 1 + i
        src = addr + 1 + i - 1
        b.clear(dst)
        _cp(b, src, dst, work)
    b.clear(addr + 1)
    b.clear(addr + 1 + f)
    _cp(b, digito, addr + 1 + f, work)

    def sat():
        _saturar(b, addr, d)
    _if_nonzero(b, flag, sat, work)
    b.clear(flag)
    _limpiar_work(b, work)


def acumular_digito_fraccion(b, addr, digito, k, work, d=DIGITOS, f=FRACC):
    """Escribe el dígito k-ésimo de la parte fraccionaria (k >= 1).

    El primer dígito tras el punto (k=1) tiene peso 10^-1 y se coloca en el
    índice f-1 de la tira; los siguientes van bajando de índice. Si k > f o
    la posición cae fuera de la tira, el dígito se ignora (truncamiento).
    Conserva la celda `digito` y no toca el signo.
    """
    assert k >= 1, k
    idx = f - k
    if 0 <= idx < d:
        celda = addr + 1 + idx
        b.clear(celda)
        _cp(b, digito, celda, work)
    _limpiar_work(b, work)


def aplicar_signo(b, addr, signo_celda, work, d=DIGITOS):
    """Copia la bandera 0/1 de `signo_celda` al signo de addr y normaliza."""
    b.clear(addr)
    _cp(b, signo_celda, addr, work)
    _normalizar_cero(b, addr, d, work)
    _limpiar_work(b, work)


def _a_entero_impl(b, a, signo, magnitud, d, f, modo, work):
    b.clear(magnitud)
    t = work + _W_T2
    for i in range(d - 1, f - 1, -1):
        b.clear(t)
        _suma_escalada(b, magnitud, t, 10, work + _W_TMP)
        b.clear(magnitud)
        _cp(b, t, magnitud, work)
        b.clear(t)
        _cp(b, a + 1 + i, magnitud, work)
    if modo != 'trunc' and f > 0:
        round_up = work + _W_F7
        b.clear(round_up)
        frac_zero = work + _W_F0
        s = work + _W_S0
        b.clear(s)
        for i in range(f):
            _cp(b, a + 1 + i, s, work)
        _is_zero_celda(b, s, frac_zero, work)
        b.clear(s)
        neg = work + _W_F2
        _cp(b, a, neg, work)
        tenths = a + 1 + f - 1
        if modo == 'medio':
            cinco = work + _W_F5
            b.set(cinco, 5)
            lt5 = work + _W_F1
            _lt(b, tenths, cinco, lt5, work)
            b.clear(cinco)

            def pon():
                b.set(round_up, 1)
            _if_zero(b, lt5, pon, work)
            b.clear(lt5)
        elif modo == 'suelo':
            def con_frac():
                def con_neg():
                    b.set(round_up, 1)
                _if_nonzero(b, neg, con_neg, work)
            _if_zero(b, frac_zero, con_frac, work)
        elif modo == 'techo':
            def con_frac():
                def con_pos():
                    b.set(round_up, 1)
                _if_zero(b, neg, con_pos, work)
            _if_zero(b, frac_zero, con_frac, work)
        elif modo == 'centro':
            cinco = work + _W_F5
            gt5 = work + _W_F1
            eq5 = work + _W_F3
            b.set(cinco, 5)
            _lt(b, cinco, tenths, gt5, work)
            b.clear(cinco)
            _eq(b, tenths, 5, eq5, work)
            s_low = work + _W_S1
            b.clear(s_low)
            for i in range(f - 1):
                _cp(b, a + 1 + i, s_low, work)
            low_zero = work + _W_F4
            _is_zero_celda(b, s_low, low_zero, work)
            b.clear(s_low)

            def pon():
                b.set(round_up, 1)

            def pos_body():
                _if_nonzero(b, gt5, pon, work)

                def si_eq():
                    _if_zero(b, low_zero, pon, work)
                _if_nonzero(b, eq5, si_eq, work)

            def neg_body():
                _if_nonzero(b, gt5, pon, work)
                _if_nonzero(b, eq5, pon, work)

            def ambos():
                _if_nonzero(b, neg, neg_body, work)
                _if_zero(b, neg, pos_body, work)

            ambos()
            b.clear(gt5)
            b.clear(eq5)
            b.clear(low_zero)
        else:
            raise ValueError('modo de redondeo desconocido: %r' % modo)
        b.clear(frac_zero)
        b.clear(neg)

        def suma_uno():
            b.add(magnitud, 1)
        _if_nonzero(b, round_up, suma_uno, work)
        b.clear(round_up)
    b.clear(signo)
    _cp(b, a, signo, work)
    iz = work + _W_F1
    _is_zero_celda(b, magnitud, iz, work)

    def limpia_signo():
        b.clear(signo)
    _if_nonzero(b, iz, limpia_signo, work)
    b.clear(iz)


def a_entero(b, a, signo, magnitud, work, d=DIGITOS, f=FRACC, modo='trunc'):
    """Convierte el valor fijo decimal `a` a entero (signo y magnitud en celda).

    Escribe en `signo` una bandera 0/1 y en `magnitud` el entero sin signo en
    una celda de 64 bits, redondeando según `modo`:

      'trunc'  hacia cero (por defecto)
      'medio'  al entero más cercano con medio alejándose de cero
      'suelo'  hacia menos infinito
      'techo'  hacia más infinito
      'centro' ceil(valor - 1/2), el menor entero Y con Y+1/2 >= valor, que
               reproduce el muestreo en el centro del píxel de row_of_fixed

    La conversión a celda usa Horner con copias lineales (sin bucles por
    magnitud). El signo del cero resultante es 0.
    """
    assert modo in ('trunc', 'medio', 'suelo', 'techo', 'centro'), modo
    assert 0 <= f <= d, (f, d)
    _preparar(b, work)
    _a_entero_impl(b, a, signo, magnitud, d, f, modo, work)
    _limpiar_work(b, work)


def a_pixel(b, a, signo, magnitud, work, d=DIGITOS, f=FRACC):
    """Convierte a píxel con muestreo central: equivale a a_entero(..., 'centro')."""
    a_entero(b, a, signo, magnitud, work, d, f, 'centro')


def suma_repetida(b, cnt, dst, src, tmp):
    """dst += cnt * src; cnt = 0, conservando src. Idioma multiply-add.

    Emite exactamente el bucle `while cnt: dst += src; cnt -= 1` con copia
    lineal de src (los dos bucles lineales internos de bfasm). Es el patrón
    que bf2c puede reconocer tras plegar sus copias internas para bajar el
    bucle a `dst += cnt * src; cnt = 0` en O(1). Sin ese plegado cuesta cnt
    vueltas exteriores (cnt suele ser un dígito 0..9). `cnt`, `dst` y `src`
    deben ser distintas entre sí; `tmp` debe valer 0, ser distinto de ellas
    y queda a 0.
    """
    assert tmp != cnt and tmp != dst and tmp != src
    assert cnt != dst and cnt != src and dst != src
    b.clear(tmp)
    b.while_(cnt, lambda: (b.copy(src, dst, tmp), b.sub(cnt, 1)))


def producto_digito(b, a, c, salida, work):
    """salida = a * c para dos celdas dígito 0..9, conservando a y c.

    Usa el idioma de suma_repetida para que un bf2c con plegado multiply-add
    lo convierta en una asignación C O(1); si no, cuesta a vueltas (<= 9).
    """
    _preparar(b, work)
    cnt = work + _W_CNT
    b.clear(cnt)
    _cp(b, a, cnt, work)
    b.clear(salida)
    suma_repetida(b, cnt, salida, c, work + _W_TMP)
    b.clear(cnt)
    _limpiar_work(b, work)
