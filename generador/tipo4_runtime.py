"""Intérprete en runtime de funciones PDF tipo 4 (PostScript calculadora) en Brainfuck.

Incluye el intérprete BF de tamaño fijo (todas las ramas) o reducido a los
opcodes usados, un intérprete de referencia en Python con la misma semántica
de punto fijo/pila/presupuesto, y la API de carga de tokens en runtime para
conectar FunctionType 4 de sombreados PDF (`sombreado.py` / `int_sombreado`).

Frontera construcción/ejecución
-------------------------------
`codificar_programa(texto)` / `codificar_tokens(tokens)` (Python) convierten
el texto o un iterador de tokens que llega del PDF en celdas de bytecode: un
opcode por instrucción, literales con signo y 8 dígitos, y destinos de salto
absolutos ya resueltos (`{...} if`, `{...}{...} ifelse`, `{...} repeat`).
`emitir_interprete(b, disp, n_entradas, presupuesto, opcodes=None)` emite
Brainfuck puro (ocho órdenes, macros de `bfasm.BF`) que lee esos opcodes,
literales y saltos de la matriz del programa en runtime; su código no conoce
la función si `opcodes=None` (52,8 MB con los 45 opcodes). Con
`opcodes=opcodes_usados(celdas)` sólo emite las ramas alcanzables: el BF baja
a ~0,2-8 MB según los operadores usados (por ejemplo `add` ~0,1 MB, `div` o
`sqrt` ~1,8 MB, `sin` 5,9 MB, `atan` 8,0 MB). `construir(...)` usa
`solo_usados=True` por defecto; `construir(..., solo_usados=False)` o
`emitir_interprete(..., opcodes=None)` emiten el intérprete completo fijo.
`construir_tokens(b, disp, tokens, ...)` hace lo mismo con un iterador de
tokens (sin materializar antes el texto entero).

Representación, API y semántica
-------------------------------
- Número: signo (0/1) + D=8 dígitos decimales little-endian, punto fijo con
  F=4 decimales (dígito i pesa 10^(i-F)); rango ±9999.9999 (unidades
  ±99 999 999), resolución 1e-4, saturación. Enteros y reales comparten
  representación; booleanos son 0/1. `cvi`/`truncate` truncan hacia cero;
  `round` = floor(x+0.5) (empate hacia el mayor, como PLRM); `floor` y
  `ceiling` redondean hacia -/+ infinito con saturación al borde.
- Pila: MAXP=16 ranuras de N=9 celdas en una matriz indexada con `indice.py`
  (base B_ST=920, corredor C_ST=770); SP es la profundidad y SNEXT=SP*N.
  Underflow/overflow de pila, `copy` con n negativo o n>16 o SP+n>16,
  `index`/`roll` fuera de pila abortan limpiamente (ABORTO=1).
- Programa: matriz indexada (base B_PR=18384, corredor C_PR=10188) de hasta
  MAXPC=8192 celdas. Literales y saltos se validan al codificar; textos de
  más de MAX_TEXTO=4 000 000 bytes, más de MAX_TOKENS=200 000 tokens o
  anidamiento >64 lanzan `ProgramaDemasiadoGrande` sin recorrer el resto.
- Presupuesto: PASOS se inicializa a `presupuesto` (defecto 20000), se
  decrementa por instrucción y al agotarse o ante error de pila/estructura
  pone ABORTO=1 y termina el bucle. `repeat` anidado máximo MAXR=4. El
  coste de cada operador es acotado (dígitos/limbs, bucles <=15 vueltas para
  ángulos/exp/ln/sqrt; nunca O(valor)), así que entradas hostiles y bucles
  sin cota abortan o se rechazan en tiempo acotado. Los topes son límites
  genéricos de recursos (tamaño de texto, tokens, bytecode, pila, anidamiento
  y pasos), no dependen del contenido ni del nombre del PDF.
- Errores y casos límite: div/idiv/mod por cero dan 0; sqrt de negativo da 0;
  ln/log de x<=0 dan 0; exp satura a 9999.9999 arriba y da 0 por debajo de
  ~e^-9.21; sin/cos/atan usan grados (atan(num, den) = atan2(num, den) % 360
  en [0,360)).
- Operadores activos: literales enteros/reales (con exponente), `add sub mul
  div idiv mod neg abs sqrt truncate cvi cvr floor ceiling round sin cos atan
  exp ln log`, comparaciones `eq ne gt ge lt le`, lógicos `and or not xor
  true false`, control `if ifelse repeat` (extensión con pila de marcos) y
  pila `dup exch pop copy index roll count`.

Precisión (coma fija acotada, sin tablas externas)
--------------------------------------------------
- add/sub/neg/abs/comparaciones: exactos con saturación; mul/div/idiv/mod
  truncan cada resultado a 4 decimales (error < 1e-4 por operación).
- sqrt: Newton de 10 iteraciones fijas y división exacta por 2 en coma fija;
  error absoluto <= 1e-4 en ±[0, 9999.9999] (negativo -> 0).
- sin/cos: reducción exacta del ángulo en grados mod 360 por dígitos (sin
  bucles O(ángulo)); simetría a [-45,45] y polinomios de Taylor en coma fija
  interna F=6 (rad = u * 0.017453; coeficientes 1/6,1/120,1/5040...) con
  truncado final a F=4; error absoluto <= 0.0002.
- atan: cociente small/big calculado en F=6, reducción de |t|>0.414214 con
  u=(1-t)/(1+t) y serie impar en grados hasta t^13; cuadrantes exactos en
  F=4; error <= 0.0003 grados (los casos num/den=0 son exactos).
- exp: reducción por ln(2) con ln2=0.6931472 en F=7, serie par/impar hasta
  r^8/8! y escalado exacto 2^k por duplicación binaria/división sucesiva;
  error relativo < 1e-6 (absoluto <= 0.005 cerca del máximo 9999.9999).
- ln/log: mantisa decimal exacta en F=6, normalización binaria dividiendo
  por 2, serie atanh en u=(m-1)/(m+1) hasta u^10/11 y constantes
  ln2=0.693147, ln10=2.302585, log10(e)=0.434294 en F=6; error <= 0.0003.
- El intérprete de referencia `ejecutar_referencia` usa math en Python
  redondeando al último dígito representable; sirve para comparar con el BF
  dentro de esas tolerancias (no pretende bit-igualdad en transcendentales).

Uso y API de sombreados
-----------------------
      d = Disposicion()
      b = BF()
      construir(b, d, '{ add }', entradas=(1.5, 2.25), presupuesto=5000)
      # leer d.ABORTO, d.SP y digitos.volcar(b, d.RES, D)

      # tokens que llegan en runtime (iterador de cadenas):
      celdas = construir_tokens(b, d, iterador_tokens, entradas=(x, y))

      # función Type 4 de un sombreado PDF (str/bytes/tokens/dict/objeto
      # con .texto, p. ej. lector.FuncionPDF o el diccionario de sombreado):
      prog = SombreadoTipo4(dic_sombreado_funcion, presupuesto=20000)
      if prog.compatible:
          disp = prog.emitir_bf(b, entradas=(x, y))
      # o directamente:
      disp = emitir_sombreado_bf(b, funcion, entradas=(x, y))
      res = ejecutar_referencia(funcion, entradas=(x, y))

`SombreadoTipo4`/`preparar_sombreado` rechazan limpiamente funciones enormes
(compatible=False, motivo) sin lanzar; `tokens_de_sombreado` normaliza las
entradas; `compatible_tipo4_tokens` devuelve el dict de compatibilidad.
El BF generado se compila con `bf2c.py` y `cc -O0` (1-7 s según operadores);
la ejecución de una operación en C -O0 tarda ~0,15 s por el despacho BF.
"""

import math
import re
from decimal import Decimal, ROUND_HALF_EVEN

import bfasm
import digitos
import indice

D = 8
F = 4
N = D + 1
MAXP = 16
MAXPC = 8192
MAXR = 4
PRESUPUESTO = 20000
# Límites genéricos de carga (protegen de textos/streams desmedidos o
# corruptos). Son amplios y configurables; no dependen del PDF concreto.
MAX_TEXTO = 4_000_000
MAX_TOKENS = 200_000
MAX_ANIDAMIENTO = 64

LIT = 1
FIN = 0
IF = 35
JMP = 36
REP_INIT = 37
REP_END = 38

OPS = {
    'add': 2, 'sub': 3, 'mul': 4, 'div': 5, 'idiv': 6, 'mod': 7,
    'neg': 8, 'abs': 9, 'sqrt': 10, 'sin': 11, 'cos': 12, 'atan': 13,
    'exp': 14, 'ln': 15, 'log': 16, 'ceiling': 17, 'floor': 18,
    'round': 19, 'truncate': 20, 'cvi': 21, 'cvr': 22,
    'eq': 23, 'ne': 24, 'gt': 25, 'ge': 26, 'lt': 27, 'le': 28,
    'and': 29, 'or': 30, 'not': 31, 'xor': 32, 'true': 33, 'false': 34,
    'if': IF, 'jmp': JMP, 'repeat': REP_INIT, 'rep_end': REP_END,
    'dup': 39, 'exch': 40, 'pop': 41, 'copy': 42, 'index': 43,
    'roll': 44, 'count': 45,
}

_NUM = re.compile(r'^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$')


class ProgramaDemasiadoGrande(ValueError):
    """El bytecode no cabe en MAXPC celdas."""


class Disposicion:
    """Direcciones lógicas de celdas, números, pila y matrices del intérprete."""

    def __init__(self):
        self.D = D
        self.F = F
        self.N = N
        self.MAXP = MAXP
        self.MAXPC = MAXPC
        self.MAXR = MAXR
        self._sig = 10
        self._br_base = 260
        self._br_depth = 0
        self.B_ST = 920
        self.C_ST = self.B_ST - MAXP * N - 6
        self.PC = self._b()
        self.SP = self._b()
        self.SNEXT = self._b()
        self.PASOS = self._b()
        self.ABORTO = self._b()
        self.CORRIENDO = self._b()
        self.RSP = self._b()
        self.IDX = self._b()
        self.IDX2 = self._b()
        self.CNT = self._b()
        self.CNT2 = self._b()
        self.VAL = self._b()
        self.VAL2 = self._b()
        self.OP = self._b()
        self.TGT = self._b()
        self.QD = self._b()
        self.LB = self._b()
        self.LT = self._b()
        self.FL = self._b()
        self.FL2 = self._b()
        self.FL3 = self._b()
        self.DEC = self._b()
        self.BORROW = self._b()
        self.OVF = self._b()
        self.ESCERO = self._b()
        self.KC = self._b()
        self.WT = self._b()
        self.TMPI = self._b()
        self.WT2 = self._b()
        self.FLZ = self._b()
        self.CARRY = self._b()
        self.CTWO = self._b()
        self.CTEN = self._b()
        self.CMAXP = self._b()
        self.CCERO = self._b()
        self.SRC = self._b()
        self.DST = self._b()
        self.TOT = self._b()
        self.TMP3 = self._b()
        self.TMP4 = self._b()
        self.TMP5 = self._b()
        self.TMP6 = self._b()
        self.LC1 = self._b()
        self.LC2 = self._b()
        self.LC3 = self._b()
        self.VA = self._v()
        self.VB = self._v()
        self.VR = self._v()
        self.VTMP = self._v()
        self.VX = self._v()
        self.CZERO = self._v()
        self.CONE = self._v()
        self.CHALF = self._v()
        self.RES = self._v()
        self.PROD = self._b(2 * D + 1)
        self.REM = self._b(D + 1)
        self.WORK = self._b(48)
        self.B_ST = 920
        self.C_ST = self.B_ST - MAXP * N - 6
        # Matriz de bytecode y corredor de indice.py: B_PR deja sitio a
        # MAXPC celdas y al corredor sin invadir las celdas estaticas.
        self.B_PR = 2 * MAXPC + 2000
        self.C_PR = self.B_PR - (MAXPC - 1) - 5
        self.B_RCNT = self.B_PR + 200
        self.C_RCNT = self.B_RCNT - MAXR - 6
        self.B_RPC = self.B_PR + 400
        self.C_RPC = self.B_RPC - MAXR - 6
        self._br_base = 260
        self._br_depth = 0
        # Celdas auxiliares para los handlers nuevos (operadores que faltan).
        # Las celdas 260..387 están reservadas a los pares de bifurcación
        # anidados de _bifurca; _b salta ese hueco.
        self.AUX = [self._b() for _ in range(24)]
        self.V = [self._v() for _ in range(12)]
        self.RAW = self._b(13)

    def _b(self, n=1):
        """Reserva n celdas y devuelve la primera dirección."""
        a = self._sig
        if a < self._br_base and a + n > self._br_base:
            a = self._br_base + 2 * 64
        self._sig = a + n
        assert self._sig <= self.C_ST - MAXP * N - 2, ('sin sitio', self._sig)
        return a

    def _v(self):
        """Reserva un número de N celdas."""
        return self._b(N)

    def par_br(self):
        """Devuelve el par de celdas de bifurcación del nivel de anidamiento actual."""
        assert self._br_depth < 64, self._br_depth
        a = self._br_base + 2 * self._br_depth
        return a, a + 1

    def celda_pila(self, slot, campo=0):
        """Dirección física estática de un campo de una ranura."""
        return self.B_ST - (slot * N + campo)

    def celda_prog(self, pc):
        """Dirección física estática de una celda del programa."""
        return self.B_PR - pc

    def celda_res(self, campo=0):
        """Dirección física de un campo de RES."""
        return self.RES + campo


def tokenizar(texto, max_tokens=None):
    """Genera los tokens PostScript (cadenas; '{' y '}' incluidos).

    Acepta str o bytes (latin-1). Procesa `%` hasta fin de línea como
    comentario, igual que el tokenizador clásico. Si se supera `max_tokens`
    lanza ProgramaDemasiadoGrande sin haber materializado el resto.
    """
    if isinstance(texto, (bytes, bytearray)):
        texto = bytes(texto).decode('latin-1')
    n = len(texto)
    i = 0
    cuenta = 0
    while i < n:
        c = texto[i]
        if c in ' \t\r\n\f\v':
            i += 1
            continue
        if c == '%':
            j = i + 1
            while j < n and texto[j] not in '\r\n':
                j += 1
            i = j
            continue
        if c in '{}':
            yield c
            cuenta += 1
            if max_tokens is not None and cuenta > max_tokens:
                raise ProgramaDemasiadoGrande('demasiados tokens (>%d)' % max_tokens)
            i += 1
            continue
        j = i
        while j < n and texto[j] not in ' \t\r\n\f\v{}%':
            j += 1
        yield texto[i:j]
        cuenta += 1
        if max_tokens is not None and cuenta > max_tokens:
            raise ProgramaDemasiadoGrande('demasiados tokens (>%d)' % max_tokens)
        i = j


def _parsear_tokens(tokens):
    """Estructura una secuencia de tokens en listas anidadas (pilas explícitas)."""
    pila = [[]]
    for tok in tokens:
        if isinstance(tok, (bytes, bytearray)):
            tok = bytes(tok).decode('latin-1')
        tok = str(tok)
        if tok == '{':
            pila.append([])
            if len(pila) > MAX_ANIDAMIENTO:
                raise ProgramaDemasiadoGrande('anidamiento excesivo')
        elif tok == '}':
            if len(pila) < 2:
                raise ValueError('llave de cierre sin abrir')
            proc = pila.pop()
            pila[-1].append(proc)
        else:
            pila[-1].append(tok)
    if len(pila) != 1:
        raise ValueError('procedimiento sin cerrar')
    lista = pila[0]
    if len(lista) == 1 and isinstance(lista[0], list):
        return lista[0]
    return lista


def _parsear_texto(texto):
    """Tokeniza el texto en listas anidadas para los procedimientos."""
    if isinstance(texto, (bytes, bytearray)):
        texto = bytes(texto).decode('latin-1')
    if len(texto) > MAX_TEXTO:
        raise ProgramaDemasiadoGrande('texto de %d bytes > %d' % (len(texto), MAX_TEXTO))
    return _parsear_tokens(tokenizar(texto, MAX_TOKENS))


def _celdas_literal(tok):
    """Convierte un literal decimal a celdas LIT, signo y dígitos."""
    signo, digs = digitos.a_celdas(Decimal(tok), D, F)
    return [LIT, signo] + digs


def codificar_tokens(tokens, max_tokens=None):
    """Compila una secuencia/iterador de tokens PostScript a bytecode.

    API de runtime: los tokens pueden llegar de un lector incrementual
    (p. ej. sombreado.py / int_sombreado) sin construir antes el texto entero.
    Consume el iterador con perezosa: al superar MAX_TOKENS, MAXPC o el
    anidamiento lanza ProgramaDemasiadoGrande y deja de consumir.
    """
    lim = MAX_TOKENS if max_tokens is None else int(max_tokens)
    if isinstance(tokens, (str, bytes, bytearray)):
        flujo = tokenizar(tokens, lim)
    else:
        def flujo():
            for i, tok in enumerate(tokens):
                if i >= lim:
                    raise ProgramaDemasiadoGrande('demasiados tokens (>%d)' % lim)
                yield tok
        flujo = flujo()
    lista = _parsear_tokens(flujo)
    celdas = []

    def emite(ts):
        pendientes = []
        for tok in ts:
            if isinstance(tok, list):
                pendientes.append(tok)
                continue
            if _NUM.match(tok):
                celdas.extend(_celdas_literal(tok))
                if len(celdas) > MAXPC:
                    raise ProgramaDemasiadoGrande(len(celdas))
                continue
            if tok == 'if':
                if not pendientes:
                    raise ValueError('if sin procedimiento')
                cuerpo = pendientes.pop()
                pos = len(celdas)
                celdas.extend([IF, 0])
                emite(cuerpo)
                celdas[pos + 1] = len(celdas)
            elif tok == 'ifelse':
                if len(pendientes) < 2:
                    raise ValueError('ifelse sin dos procedimientos')
                p2 = pendientes.pop()
                p1 = pendientes.pop()
                pos = len(celdas)
                celdas.extend([IF, 0])
                emite(p1)
                posj = len(celdas)
                celdas.extend([JMP, 0])
                celdas[pos + 1] = len(celdas)
                emite(p2)
                celdas[posj + 1] = len(celdas)
            elif tok == 'repeat':
                if not pendientes:
                    raise ValueError('repeat sin procedimiento')
                cuerpo = pendientes.pop()
                pos = len(celdas)
                celdas.extend([REP_INIT, 0])
                emite(cuerpo)
                celdas.append(REP_END)
                celdas[pos + 1] = len(celdas)
            else:
                op = OPS.get(tok)
                if op is None:
                    raise ValueError(
                        'operador Type4 no soportado por el interprete BF: %r'
                        % (tok,))
                celdas.append(op)
            if len(celdas) > MAXPC:
                raise ProgramaDemasiadoGrande(len(celdas))

    emite(lista)
    if len(celdas) >= MAXPC:
        raise ProgramaDemasiadoGrande(len(celdas) + 1)
    celdas.append(FIN)
    return celdas


def codificar_programa(texto):
    """Compila el texto PostScript a celdas de bytecode terminadas en FIN."""
    if isinstance(texto, (bytes, bytearray)):
        texto = bytes(texto).decode('latin-1')
    if len(texto) > MAX_TEXTO:
        raise ProgramaDemasiadoGrande('texto de %d bytes > %d' % (len(texto), MAX_TEXTO))
    return codificar_tokens(tokenizar(texto, MAX_TOKENS))


def poner_programa(b, disp, celdas):
    """Escribe las celdas del bytecode en la matriz del programa."""
    assert len(celdas) <= MAXPC, len(celdas)
    for i, val in enumerate(celdas):
        b.set(disp.celda_prog(i), val)


def poner_entradas(b, disp, valores):
    """Coloca los valores de entrada en las primeras ranuras de la pila."""
    assert len(valores) <= MAXP, len(valores)
    for s, valor in enumerate(valores):
        if isinstance(valor, (int, float, Decimal, str)):
            signo, digs = digitos.a_celdas(valor, D, F)
        else:
            signo, digs = valor
        b.set(disp.celda_pila(s, 0), signo)
        for k, dig in enumerate(digs):
            b.set(disp.celda_pila(s, 1 + k), dig)
    return len(valores)


def _ini_constantes(b, d):
    """Inicializa las celdas constantes numéricas y escalares."""
    b.set(d.CTWO, 2)
    b.set(d.CTEN, 10)
    b.set(d.CMAXP, MAXP)
    b.set(d.CCERO, 0)
    for addr, valor in ((d.CZERO, 0), (d.CONE, 1), (d.CHALF, '0.5')):
        digitos.poner(b, addr, valor, d=D, f=F)


def _cero_num(b, addr):
    """Pone a cero las N celdas de un número."""
    for k in range(N):
        b.clear(addr + k)


def _copia_num(b, d, src, dst):
    """Copia un número completo entre direcciones estáticas."""
    _cero_num(b, dst)
    for k in range(N):
        b.copy(src + k, dst + k, d.WT)


def _num_es_cero(b, d, addr, out):
    """out = 1 si todos los dígitos del número son cero."""
    b.clear(d.WT2)
    for k in range(1, N):
        b.copy(addr + k, d.WT2, d.WT)
    b.set(out, 1)
    b.if_(d.WT2, lambda: b.clear(out))


def _normaliza_signo(b, d, addr):
    """Borra el signo si todos los dígitos son cero."""
    b.clear(d.WT2)
    for k in range(1, N):
        b.copy(addr + k, d.WT2, d.WT)
    b.is_zero(d.WT2, d.FLZ, d.WT, 0)
    def borra():
        b.clear(addr)
    b.if_(d.FLZ, borra)
    b.clear(d.WT2)


def _verdad(b, d, addr, out):
    """out = 1 si el número no es cero."""
    _num_es_cero(b, d, addr, d.CNT)
    b.not_(d.CNT, out, d.WT)
    b.clear(d.CNT)


def _bool_a_num(b, d, flag, addr):
    """Escribe 0/1 como número en addr."""
    _cero_num(b, addr)
    b.copy(flag, addr + 1 + F, d.WT)


def _poner_signo(b, d, sa, sc, dst):
    """dst.signo = sa XOR sc."""
    b.clear(d.NUMW_ESP if False else d.TMP3)
    b.copy(sa, d.TMP3, d.WT)
    b.copy(sc, d.TMP3, d.WT)
    b.clear(d.TMP4)
    b.eq_char(d.TMP3, 1, d.TMP4, d.WT2, d.WT)
    b.clear(d.TMP3)
    b.copy(d.TMP4, dst, d.WT)
    b.clear(d.TMP4)


def _bifurca(b, d, cond, si, no):
    """Ejecuta si() si cond != 0; si no, no(); anidable."""
    f1, f2 = d.par_br()
    d._br_depth += 1
    b.clear(f1)
    b.copy(cond, f1, d.WT)
    b.clear(f2)
    b.not_(cond, f2, d.WT)
    b.if_(f1, si)
    b.if_(f2, no)
    d._br_depth -= 1


def _if_zero(b, d, cond, body):
    """Ejecuta body() si cond == 0."""
    f = d.par_br()[0]
    d._br_depth += 1
    b.not_(cond, f, d.WT)
    b.if_(f, body)
    d._br_depth -= 1


def _if_nonzero(b, d, cond, body):
    """Ejecuta body() si cond != 0."""
    f = d.par_br()[0]
    d._br_depth += 1
    b.clear(f)
    b.copy(cond, f, d.WT)
    b.if_(f, body)
    d._br_depth -= 1


def _abortar(b, d):
    """Marca ABORTO y detiene el bucle."""
    b.set(d.ABORTO, 1)
    b.clear(d.CORRIENDO)


def _leer_pila(b, d, idx, out):
    """out = pila[idx]."""
    indice.leer_idx(b, corredor=d.C_ST, base=d.B_ST, idx=idx, out=out,
                    tmp=d.TMPI)


def _escribir_pila(b, d, idx, val):
    """pila[idx] = val."""
    indice.escribir_idx(b, corredor=d.C_ST, base=d.B_ST, idx=idx, val=val,
                        tmp=d.TMPI)


def _leer_prog(b, d, idx, out):
    """out = prog[idx]."""
    indice.leer_idx(b, corredor=d.C_PR, base=d.B_PR, idx=idx, out=out,
                    tmp=d.TMPI)


def _idx_slot(b, d, depth):
    """Deja en IDX el índice plano de la ranura a `depth` de la cima."""
    b.clear(d.IDX)
    b.copy(d.SNEXT, d.IDX, d.WT)
    b.sub(d.IDX, N * (depth + 1))


def _cargar(b, d, depth, dest):
    """Copia a dest el número de la ranura a `depth` de la cima."""
    _idx_slot(b, d, depth)
    for k in range(N):
        _leer_pila(b, d, d.IDX, dest + k)
        b.add(d.IDX, 1)


def _guardar(b, d, depth, src):
    """Escribe src en la ranura a `depth` de la cima."""
    _idx_slot(b, d, depth)
    for k in range(N):
        _escribir_pila(b, d, d.IDX, src + k)
        b.add(d.IDX, 1)


def _empujar_reg(b, d, src):
    """Empuja el número src si hay hueco; si no aborta."""
    def cabe():
        b.clear(d.IDX)
        b.copy(d.SNEXT, d.IDX, d.WT)
        for k in range(N):
            _escribir_pila(b, d, d.IDX, src + k)
            b.add(d.IDX, 1)
        b.add(d.SNEXT, N)
        b.add(d.SP, 1)
    b.lt(d.SP, d.CMAXP, d.LT, d.FL, d.FL2, d.FL3, d.WT)
    _bifurca(b, d, d.LT, cabe, lambda: _abortar(b, d))


def _pop(b, d):
    """Descuenta una ranura de la pila."""
    b.sub(d.SP, 1)
    b.sub(d.SNEXT, N)


def _hay_pila(b, d, n, body):
    """Ejecuta body() si SP >= n; si no aborta."""
    b.set(d.KC, n)
    b.lt(d.SP, d.KC, d.LT, d.FL, d.FL2, d.FL3, d.WT)
    _bifurca(b, d, d.LT, lambda: _abortar(b, d), body)


def _copia_bloque(b, d, src_idx, dst_idx, n_celdas, paso):
    """Copia n_celdas de pila[src_idx] a pila[dst_idx] avanzando `paso`."""
    b.set(d.CNT, n_celdas)
    def copia():
        _leer_pila(b, d, src_idx, d.VAL)
        _escribir_pila(b, d, dst_idx, d.VAL)
        b.add(src_idx, paso)
        b.add(dst_idx, paso)
        b.sub(d.CNT, 1)
    b.while_(d.CNT, copia)


def _entero_pila(b, d, addr, out, limite, body):
    """Extrae entero 0..limite de addr; aborta si no cumple; ejecuta body()."""
    digitos.a_entero(b, addr, d.FL, out, d.WORK, d=D, f=F, modo='trunc')
    def malo():
        _abortar(b, d)
    def no_neg():
        b.set(d.KC, limite)
        b.lt(d.KC, out, d.LT, d.FL2, d.FL3, d.WT2, d.WT)
        _bifurca(b, d, d.LT, malo, body)
    _bifurca(b, d, d.FL, malo, no_neg)
    b.clear(d.FL)


def _suma_producto_digitos(b, d, da, dc, acc):
    """acc += da * dc para dígitos 0..9 conservando ambos."""
    b.clear(d.CNT)
    b.copy(dc, d.CNT, d.WT)
    def cuerpo():
        b.copy(da, acc, d.WT)
        b.sub(d.CNT, 1)
    b.while_(d.CNT, cuerpo)


def _restar_diez_loop(b, d, cell, cuerpo):
    """Mientras cell >= 10: cell -= 10; cuerpo()."""
    b.set(d.LB, 1)
    def vuelta():
        b.lt(cell, d.CTEN, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        _bifurca(b, d, d.LT, lambda: b.clear(d.LB),
                 lambda: (b.sub(cell, 10), cuerpo()))
    b.while_(d.LB, vuelta)


def _mul_num_f(b, d, a, c, dst, f=None):
    """dst = a * c en punto fijo de escala f (por defecto F), con saturación."""
    if f is None:
        f = F
    for k in range(2 * D + 1):
        b.clear(d.PROD + k)
    for i in range(D):
        for j in range(D):
            _suma_producto_digitos(b, d, a + 1 + i, c + 1 + j, d.PROD + i + j)
    for k in range(2 * D - 1):
        _restar_diez_loop(b, d, d.PROD + k,
                          lambda k=k: b.add(d.PROD + k + 1, 1))
    b.clear(d.OVF)
    for k in range(f + D, 2 * D):
        b.copy(d.PROD + k, d.OVF, d.WT)
    _cero_num(b, dst)
    _poner_signo(b, d, a, c, dst)
    def normal():
        for k in range(D):
            b.copy(d.PROD + f + k, dst + 1 + k, d.WT)
    def satura():
        for k in range(D):
            b.set(dst + 1 + k, 9)
    _bifurca(b, d, d.OVF, satura, normal)
    _normaliza_signo(b, d, dst)


def _mul_num(b, d, a, c, dst):
    """dst = a * c en punto fijo decimal con signo y saturación."""
    _mul_num_f(b, d, a, c, dst, F)


def _comparar_digitos(b, d, x, n, c, out_menor):
    """out_menor = 1 si la magnitud x[0..n-1] < magnitud c.

    Compara lexicograficamente de dígito alto a bajo; se detiene en el
    primer dígito distinto (DEC). Conserva x y c.
    """
    b.clear(out_menor)
    b.clear(d.DEC)
    for k in range(n - 1, -1, -1):
        def compara(k=k):
            xk = x + k
            yk = (c + 1 + k) if k < D else d.CCERO
            # menor = x<y se guarda en TMP3 (b.lt usa FL/FL2/FL3/WT como
            # temporales y los deja a cero; LT es su salida).
            b.lt(xk, yk, d.LT, d.FL, d.FL2, d.FL3, d.WT)
            b.clear(d.TMP3)
            b.copy(d.LT, d.TMP3, d.WT)
            b.lt(yk, xk, d.LT, d.FL, d.FL2, d.FL3, d.WT)
            b.clear(d.TMP4)
            b.copy(d.LT, d.TMP4, d.WT)
            b.clear(d.LT)
            def menor():
                b.set(out_menor, 1)
                b.set(d.DEC, 1)
            def mayor():
                b.set(d.DEC, 1)
            b.if_(d.TMP3, menor)
            b.if_(d.TMP4, mayor)
            b.clear(d.TMP3)
            b.clear(d.TMP4)
        _if_zero(b, d, d.DEC, compara)
    b.clear(d.DEC)


def _restar_divisor(b, d, rem, n, c):
    """rem[0..n-1] -= magnitud de c con préstamo."""
    b.clear(d.BORROW)
    for k in range(n):
        yk = (c + 1 + k) if k < D else d.CCERO
        rk = rem + k
        b.sub_cell(rk, yk, d.WT)
        b.sub_cell(rk, d.BORROW, d.WT)
        b.lt(rk, d.CTEN, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        _bifurca(b, d, d.LT, lambda rk=rk: b.clear(d.BORROW),
                 lambda rk=rk: (b.add(rk, 10), b.set(d.BORROW, 1)))
    b.clear(d.BORROW)


def _division_num(b, d, a, c, dst, modo, f=None):
    """Divide a entre c: modo 'div', 'idiv' o 'mod' en escala f (defecto F)."""
    if f is None:
        f = F
    _num_es_cero(b, d, c, d.ESCERO)
    def cero():
        _cero_num(b, dst)
    def calcula():
        for k in range(D + 1):
            b.clear(d.REM + k)
        _cero_num(b, dst)
        b.clear(d.OVF)
        if modo == 'div':
            pasos = list(range(D + f - 1, -1, -1))
        else:
            pasos = list(range(D - 1, -1, -1))
        for s in pasos:
            for k in range(D, 0, -1):
                b.clear(d.REM + k)
                b.copy(d.REM + k - 1, d.REM + k, d.WT)
            b.clear(d.REM)
            if modo == 'div':
                if s >= f:
                    b.copy(a + 1 + (s - f), d.REM, d.WT)
            else:
                b.copy(a + 1 + s, d.REM, d.WT)
            b.clear(d.QD)
            b.set(d.LB, 1)
            def resta_loop():
                _comparar_digitos(b, d, d.REM, D + 1, c, d.LT)
                def parar():
                    b.clear(d.LB)
                def resta():
                    _restar_divisor(b, d, d.REM, D + 1, c)
                    b.add(d.QD, 1)
                _bifurca(b, d, d.LT, parar, resta)
            b.while_(d.LB, resta_loop)
            if modo == 'div':
                if s < D:
                    b.clear(dst + 1 + s)
                    b.copy(d.QD, dst + 1 + s, d.WT)
                else:
                    _if_nonzero(b, d, d.QD, lambda: b.set(d.OVF, 1))
            elif modo == 'idiv':
                pos = s + f
                if pos < D:
                    b.clear(dst + 1 + pos)
                    b.copy(d.QD, dst + 1 + pos, d.WT)
                else:
                    _if_nonzero(b, d, d.QD, lambda: b.set(d.OVF, 1))
        if modo == 'mod':
            for k in range(D):
                b.clear(dst + 1 + k)
                b.copy(d.REM + k, dst + 1 + k, d.WT)
            b.clear(dst)
            b.copy(a, dst, d.WT)
        else:
            _poner_signo(b, d, a, c, dst)
        def satura():
            for k in range(D):
                b.set(dst + 1 + k, 9)
        _if_nonzero(b, d, d.OVF, satura)
        _normaliza_signo(b, d, dst)
    _bifurca(b, d, d.ESCERO, cero, calcula)


def _h_lit(b, d):
    """Empuja el literal en línea (N celdas tras el opcode)."""
    def empuja():
        b.clear(d.IDX)
        b.copy(d.SNEXT, d.IDX, d.WT)
        b.clear(d.IDX2)
        b.copy(d.PC, d.IDX2, d.WT)
        b.set(d.CNT, N)
        def copia():
            _leer_prog(b, d, d.IDX2, d.VAL)
            _escribir_pila(b, d, d.IDX, d.VAL)
            b.add(d.IDX, 1)
            b.add(d.IDX2, 1)
            b.sub(d.CNT, 1)
        b.while_(d.CNT, copia)
        b.add(d.SNEXT, N)
        b.add(d.SP, 1)
        b.add(d.PC, N)
    b.lt(d.SP, d.CMAXP, d.LT, d.FL, d.FL2, d.FL3, d.WT)
    _bifurca(b, d, d.LT, empuja, lambda: _abortar(b, d))


def _h_binaria(b, d, fn):
    """Aplica fn(VA, VB, VR) a los dos números superiores."""
    def cuerpo():
        _cargar(b, d, 1, d.VA)
        _cargar(b, d, 0, d.VB)
        fn()
        _guardar(b, d, 1, d.VR)
        _pop(b, d)
    _hay_pila(b, d, 2, cuerpo)


def _h_unaria(b, d, fn):
    """Aplica fn(VA, VR) al número superior."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)
        fn()
        _guardar(b, d, 0, d.VR)
    _hay_pila(b, d, 1, cuerpo)


def _h_add(b, d):
    """add: suma."""
    _h_binaria(b, d, lambda: digitos.sumar(
        b, d.VA, d.VB, d.VR, d.WORK, d=D))


def _h_sub(b, d):
    """sub: VA - VB."""
    _h_binaria(b, d, lambda: digitos.restar(
        b, d.VA, d.VB, d.VR, d.WORK, d=D))


def _h_mul(b, d):
    """mul: producto."""
    _h_binaria(b, d, lambda: _mul_num(b, d, d.VA, d.VB, d.VR))


def _h_div(b, d):
    """div: división real."""
    _h_binaria(b, d, lambda: _division_num(b, d, d.VA, d.VB, d.VR, 'div'))


def _h_idiv(b, d):
    """idiv: cociente entero."""
    _h_binaria(b, d, lambda: _division_num(b, d, d.VA, d.VB, d.VR, 'idiv'))


def _h_mod(b, d):
    """mod: resto con signo del dividendo."""
    _h_binaria(b, d, lambda: _division_num(b, d, d.VA, d.VB, d.VR, 'mod'))


def _h_neg(b, d):
    """neg: cambia el signo."""
    def fn():
        digitos.negar(b, d.VA, d.VR, d.WORK, d=D)
    _h_unaria(b, d, fn)


def _h_abs(b, d):
    """abs: valor absoluto."""
    def fn():
        digitos.copiar(b, d.VA, d.VR, d.WORK, d=D)
        b.clear(d.VR)
    _h_unaria(b, d, fn)


def _h_copia_simple(b, d):
    """cvr: identidad en la representación unificada."""
    def fn():
        digitos.copiar(b, d.VA, d.VR, d.WORK, d=D)
    _h_unaria(b, d, fn)


def _h_trunc(b, d):
    """truncate/cvi: borra la parte fraccionaria."""
    def fn():
        digitos.copiar(b, d.VA, d.VR, d.WORK, d=D)
        for k in range(F):
            b.clear(d.VR + 1 + k)
        _normaliza_signo(b, d, d.VR)
    _h_unaria(b, d, fn)


def _hay_frac(b, d, addr, out):
    """out = 1 si hay algún dígito fraccionario distinto de cero."""
    b.clear(d.WT2)
    for k in range(F):
        b.copy(addr + 1 + k, d.WT2, d.WT)
    b.is_nonzero(d.WT2, out, d.FL2)
    b.clear(d.WT2)


def _inc_entero(b, d, addr):
    """Incrementa la parte entera de addr con acarreo y satura si desborda."""
    b.set(d.CARRY, 1)
    for k in range(F, D):
        def haz(k=k):
            b.add(addr + 1 + k, 1)
            b.lt(addr + 1 + k, d.CTEN, d.LT, d.FL, d.FL2, d.FL3, d.WT)
            def acaba():
                b.clear(d.CARRY)
            def rebasa():
                b.clear(addr + 1 + k)
            _bifurca(b, d, d.LT, acaba, rebasa)
        _if_nonzero(b, d, d.CARRY, haz)
    # si el acarreo salió del dígito más alto, saturar a 9999.9999
    def satura():
        for k in range(D):
            b.set(addr + 1 + k, 9)
        b.clear(d.CARRY)
    _if_nonzero(b, d, d.CARRY, satura)
    b.clear(d.CARRY)


def _redondea_a_entero(b, d, addr):
    """Aplica floor a addr."""
    _hay_frac(b, d, addr, d.ESCERO)
    b.clear(d.TMP5)
    b.copy(addr, d.TMP5, d.WT)
    for k in range(F):
        b.clear(addr + 1 + k)
    b.clear(d.TMP6)
    b.and_(d.ESCERO, d.TMP5, d.TMP6, d.WT)
    _if_nonzero(b, d, d.TMP6, lambda: _inc_entero(b, d, addr))
    _normaliza_signo(b, d, addr)
    b.clear(d.ESCERO)
    b.clear(d.TMP5)
    b.clear(d.TMP6)


def _h_floor(b, d):
    """floor: hacia menos infinito."""
    def fn():
        digitos.copiar(b, d.VA, d.VR, d.WORK, d=D)
        _redondea_a_entero(b, d, d.VR)
    _h_unaria(b, d, fn)


def _h_ceil(b, d):
    """ceiling: hacia más infinito."""
    def fn():
        digitos.copiar(b, d.VA, d.VR, d.WORK, d=D)
        _hay_frac(b, d, d.VR, d.ESCERO)
        b.clear(d.TMP5)
        b.not_(d.VR, d.TMP5, d.WT)
        for k in range(F):
            b.clear(d.VR + 1 + k)
        b.clear(d.TMP6)
        b.and_(d.ESCERO, d.TMP5, d.TMP6, d.WT)
        _if_nonzero(b, d, d.TMP6, lambda: _inc_entero(b, d, d.VR))
        _normaliza_signo(b, d, d.VR)
        b.clear(d.ESCERO)
        b.clear(d.TMP5)
        b.clear(d.TMP6)
    _h_unaria(b, d, fn)


def _h_round(b, d):
    """round: floor(x + 0.5)."""
    def fn():
        digitos.sumar(b, d.VA, d.CHALF, d.VR, d.WORK, d=D)
        _redondea_a_entero(b, d, d.VR)
    _h_unaria(b, d, fn)


def _h_sqrt(b, d):
    """sqrt: Newton con 10 iteraciones fijas y división por 2 exacta; negativo da 0."""
    def fn():
        def cero():
            _cero_num(b, d.VR)
        def calcula():
            _cero_num(b, d.VX)
            b.set(d.VX + 1 + F, 1)   # aproximación inicial 1.0
            b.set(d.CNT, 10)
            def itera():
                _division_num(b, d, d.VA, d.VX, d.VR, 'div')
                digitos.sumar(b, d.VX, d.VR, d.VTMP, d.WORK, d=D)
                digitos.dividir_entero(b, d.VTMP, 2, d.VR, d.WORK, d=D)
                _copia_num(b, d, d.VR, d.VX)
                b.sub(d.CNT, 1)
            b.while_(d.CNT, itera)
            _copia_num(b, d, d.VX, d.VR)
        _bifurca(b, d, d.VA, cero, calcula)
    _h_unaria(b, d, fn)

def _relacion(b, d, modo):
    """Compara VA y VB y deja 0/1 en VR."""
    def fn():
        digitos.comparar(b, d.VA, d.VB, d.FL, d.FL2, d.WORK, d=D)
        b.clear(d.FL3)
        if modo == 'eq':
            b.is_zero(d.FL, d.TMP5, d.WT)
            b.is_zero(d.FL2, d.TMP6, d.WT)
            b.and_(d.TMP5, d.TMP6, d.FL3, d.WT)
            b.clear(d.TMP5)
            b.clear(d.TMP6)
        elif modo == 'ne':
            b.is_zero(d.FL, d.TMP5, d.WT)
            b.is_zero(d.FL2, d.TMP6, d.WT)
            b.and_(d.TMP5, d.TMP6, d.FL3, d.WT)
            b.not_(d.FL3, d.TMP3, d.WT)
            b.clear(d.FL3)
            b.copy(d.TMP3, d.FL3, d.WT)
            b.clear(d.TMP5)
            b.clear(d.TMP6)
            b.clear(d.TMP3)
        elif modo == 'gt':
            b.copy(d.FL2, d.FL3, d.WT)
        elif modo == 'lt':
            b.copy(d.FL, d.FL3, d.WT)
        elif modo == 'ge':
            b.not_(d.FL, d.FL3, d.WT)
        elif modo == 'le':
            b.not_(d.FL2, d.FL3, d.WT)
        _bool_a_num(b, d, d.FL3, d.VR)
        b.clear(d.FL)
        b.clear(d.FL2)
        b.clear(d.FL3)
    _h_binaria(b, d, fn)


def _h_bool(b, d, modo):
    """and/or/xor lógicos sobre los dos números superiores."""
    def fn():
        _verdad(b, d, d.VA, d.FL)
        _verdad(b, d, d.VB, d.FL2)
        b.clear(d.FL3)
        if modo == 'and':
            b.and_(d.FL, d.FL2, d.FL3, d.WT)
        elif modo == 'or':
            b.or_(d.FL, d.FL2, d.FL3, d.WT)
        else:
            b.copy(d.FL, d.TMP5, d.WT)
            b.copy(d.FL2, d.TMP5, d.WT)
            b.lt(d.TMP5, d.CTWO, d.FL3, d.FL2, d.WT, d.WT2)
            b.clear(d.TMP5)
        _bool_a_num(b, d, d.FL3, d.VR)
        b.clear(d.FL)
        b.clear(d.FL2)
        b.clear(d.FL3)
    _h_binaria(b, d, fn)


def _h_not(b, d):
    """not lógico."""
    def fn():
        _num_es_cero(b, d, d.VA, d.FL)
        _bool_a_num(b, d, d.FL, d.VR)
        b.clear(d.FL)
    _h_unaria(b, d, fn)


def _h_const_bool(b, d, valor):
    """Empuja true (1) o false (0)."""
    if valor:
        _copia_num(b, d, d.CONE, d.VR)
    else:
        _copia_num(b, d, d.CZERO, d.VR)
    _empujar_reg(b, d, d.VR)


def _h_if(b, d):
    """if: consume la condición; si es falsa salta al destino."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)
        _verdad(b, d, d.VA, d.ESCERO)
        _pop(b, d)
        _leer_prog(b, d, d.PC, d.TGT)
        def falso():
            b.clear(d.PC)
            b.copy(d.TGT, d.PC, d.WT)
        def verdad():
            b.add(d.PC, 1)
        _bifurca(b, d, d.ESCERO, verdad, falso)
    _hay_pila(b, d, 1, cuerpo)


def _h_jmp(b, d):
    """jmp incondicional."""
    _leer_prog(b, d, d.PC, d.TGT)
    b.clear(d.PC)
    b.copy(d.TGT, d.PC, d.WT)


def _h_rep_init(b, d):
    """repeat: consume el contador y abre marco o salta al final."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)
        _pop(b, d)
        digitos.a_entero(b, d.VA, d.FL, d.QD, d.WORK, d=D, f=F, modo='trunc')
        _leer_prog(b, d, d.PC, d.TGT)
        def salta():
            b.clear(d.PC)
            b.copy(d.TGT, d.PC, d.WT)
        def no_salta():
            b.add(d.PC, 1)
            b.clear(d.TMP5)
            b.is_zero(d.QD, d.TMP5, d.WT)
            def fin_de_cero():
                b.clear(d.PC)
                b.copy(d.TGT, d.PC, d.WT)
            def positivo():
                def hay():
                    b.clear(d.IDX)
                    b.copy(d.RSP, d.IDX, d.WT)
                    _escribir_rcnt(b, d, d.IDX, d.QD)
                    b.clear(d.IDX)
                    b.copy(d.RSP, d.IDX, d.WT)
                    _escribir_rpc(b, d, d.IDX, d.PC)
                    b.add(d.RSP, 1)
                def no_hay():
                    _abortar(b, d)
                b.set(d.KC, MAXR)
                b.lt(d.RSP, d.KC, d.LT, d.TMP6, d.WT, d.WT2)
                _bifurca(b, d, d.LT, hay, no_hay)
            _bifurca(b, d, d.TMP5, fin_de_cero, positivo)
            b.clear(d.TMP5)
        _bifurca(b, d, d.FL, salta, no_salta)
    _hay_pila(b, d, 1, cuerpo)


def _h_rep_end(b, d):
    """rep_end: decrementa el marco y repite o lo cierra."""
    b.clear(d.TMP5)
    b.is_zero(d.RSP, d.TMP5, d.WT)
    def no_marco():
        _abortar(b, d)
    def marco():
        b.clear(d.IDX)
        b.copy(d.RSP, d.IDX, d.WT)
        b.sub(d.IDX, 1)
        _leer_rcnt(b, d, d.IDX, d.VAL)
        b.sub(d.VAL, 1)
        b.clear(d.TMP6)
        b.is_zero(d.VAL, d.TMP6, d.WT)
        def cierra():
            b.sub(d.RSP, 1)
        def sigue():
            _escribir_rcnt(b, d, d.IDX, d.VAL)
            b.clear(d.VAL2)
            _leer_rpc(b, d, d.IDX, d.VAL2)
            b.clear(d.PC)
            b.copy(d.VAL2, d.PC, d.WT)
        _bifurca(b, d, d.TMP6, cierra, sigue)
        b.clear(d.TMP6)
    _bifurca(b, d, d.TMP5, no_marco, marco)
    b.clear(d.TMP5)


def _escribir_rcnt(b, d, idx, val):
    """Escribe el contador de un marco de repeat."""
    indice.escribir_idx(b, corredor=d.C_RCNT, base=d.B_RCNT, idx=idx,
                        val=val, tmp=d.TMPI)


def _leer_rcnt(b, d, idx, out):
    """Lee el contador de un marco de repeat."""
    indice.leer_idx(b, corredor=d.C_RCNT, base=d.B_RCNT, idx=idx, out=out,
                    tmp=d.TMPI)


def _escribir_rpc(b, d, idx, val):
    """Escribe el pc de cuerpo de un marco de repeat."""
    indice.escribir_idx(b, corredor=d.C_RPC, base=d.B_RPC, idx=idx,
                        val=val, tmp=d.TMPI)


def _leer_rpc(b, d, idx, out):
    """Lee el pc de cuerpo de un marco de repeat."""
    indice.leer_idx(b, corredor=d.C_RPC, base=d.B_RPC, idx=idx, out=out,
                    tmp=d.TMPI)


def _h_dup(b, d):
    """dup: duplica la cima."""
    def cuerpo():
        _cargar(b, d, 0, d.VTMP)
        _empujar_reg(b, d, d.VTMP)
    _hay_pila(b, d, 1, cuerpo)


def _h_exch(b, d):
    """exch: intercambia las dos ranuras superiores."""
    def cuerpo():
        _idx_slot(b, d, 0)
        b.clear(d.IDX2)
        b.copy(d.IDX, d.IDX2, d.WT)
        b.sub(d.IDX2, N)
        b.set(d.CNT, N)
        def campo():
            _leer_pila(b, d, d.IDX, d.VAL)
            _leer_pila(b, d, d.IDX2, d.VAL2)
            _escribir_pila(b, d, d.IDX, d.VAL2)
            _escribir_pila(b, d, d.IDX2, d.VAL)
            b.add(d.IDX, 1)
            b.add(d.IDX2, 1)
            b.sub(d.CNT, 1)
        b.while_(d.CNT, campo)
    _hay_pila(b, d, 2, cuerpo)


def _h_pop(b, d):
    """pop: descarta la cima."""
    _hay_pila(b, d, 1, lambda: _pop(b, d))


def _slot_a_reg(b, d, idx_cell, reg):
    """Copia la ranura de pila en idx_cell al número estático reg."""
    for k in range(N):
        b.clear(d.TMP6)
        b.copy(idx_cell, d.TMP6, d.WT)
        b.add(d.TMP6, k)
        _leer_pila(b, d, d.TMP6, reg + k)


def _reg_a_slot(b, d, reg, idx_cell):
    """Copia el número estático reg a la ranura de pila en idx_cell."""
    for k in range(N):
        b.clear(d.TMP6)
        b.copy(idx_cell, d.TMP6, d.WT)
        b.add(d.TMP6, k)
        _escribir_pila(b, d, d.TMP6, reg + k)


def _copia_slot_avanza(b, d, src_idx, dst_idx):
    """Copia una ranura de pila y avanza ambos índices N celdas."""
    b.set(d.LC1, N)
    def paso():
        _leer_pila(b, d, src_idx, d.VAL)
        _escribir_pila(b, d, dst_idx, d.VAL)
        b.add(src_idx, 1)
        b.add(dst_idx, 1)
        b.sub(d.LC1, 1)
    b.while_(d.LC1, paso)


def _h_copy(b, d):
    """copy: a1..an n -> a1..an a1..an."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)
        _pop(b, d)
        def con_n():
            b.lt(d.SP, d.QD, d.LT, d.FL, d.FL2, d.FL3, d.WT)
            def malo():
                _abortar(b, d)
            def bueno():
                b.clear(d.TOT)
                b.clear(d.LC2)
                b.copy(d.QD, d.LC2, d.WT)
                def acumula():
                    b.add(d.TOT, N)
                    b.sub(d.LC2, 1)
                b.while_(d.LC2, acumula)
                b.clear(d.SRC)
                b.copy(d.SNEXT, d.SRC, d.WT)
                b.sub_cell(d.SRC, d.TOT, d.WT)
                b.clear(d.DST)
                b.copy(d.SNEXT, d.DST, d.WT)
                b.clear(d.LC2)
                b.copy(d.TOT, d.LC2, d.WT)
                def copia():
                    _leer_pila(b, d, d.SRC, d.VAL)
                    _escribir_pila(b, d, d.DST, d.VAL)
                    b.add(d.SRC, 1)
                    b.add(d.DST, 1)
                    b.sub(d.LC2, 1)
                b.while_(d.LC2, copia)
                b.copy(d.TOT, d.SNEXT, d.WT)
                b.copy(d.QD, d.SP, d.WT)
            _bifurca(b, d, d.LT, malo, bueno)
        _entero_pila(b, d, d.VA, d.QD, MAXP, con_n)
    _hay_pila(b, d, 1, cuerpo)


def _h_index(b, d):
    """index: a1..an n -> a1..an a(n)."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)
        _pop(b, d)
        def con_n():
            b.clear(d.TMP3)
            b.copy(d.QD, d.TMP3, d.WT)
            b.add(d.TMP3, 1)
            b.lt(d.SP, d.TMP3, d.LT, d.FL, d.FL2, d.FL3, d.WT)
            def malo():
                _abortar(b, d)
            def bueno():
                b.clear(d.SRC)
                b.copy(d.SNEXT, d.SRC, d.WT)
                b.clear(d.LC2)
                b.copy(d.TMP3, d.LC2, d.WT)
                def resta():
                    b.sub(d.SRC, N)
                    b.sub(d.LC2, 1)
                b.while_(d.LC2, resta)
                _slot_a_reg(b, d, d.SRC, d.VTMP)
                _empujar_reg(b, d, d.VTMP)
            _bifurca(b, d, d.LT, malo, bueno)
        _entero_pila(b, d, d.VA, d.QD, MAXP, con_n)
    _hay_pila(b, d, 1, cuerpo)


def _h_roll(b, d):
    """roll: a1..an n j -> rotación circular de las n cimas."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)
        _pop(b, d)
        digitos.a_entero(b, d.VA, d.FL, d.TMP3, d.WORK, d=D, f=F, modo='trunc')
        b.clear(d.TMP4)
        b.copy(d.FL, d.TMP4, d.WT)
        b.clear(d.FL)
        b.set(d.KC, 16)
        b.lt(d.KC, d.TMP3, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        def malo():
            _abortar(b, d)
        def mag_ok():
            _hay_pila(b, d, 1, lambda: _roll_n(b, d))
        _bifurca(b, d, d.LT, malo, mag_ok)
    _hay_pila(b, d, 1, cuerpo)


def _roll_n(b, d):
    """Extrae n del tope y comprueba que cabe en la pila."""
    _cargar(b, d, 0, d.VA)
    _pop(b, d)
    _entero_pila(b, d, d.VA, d.QD, MAXP, lambda: _roll_aplica(b, d))


def _roll_aplica(b, d):
    """Valida n <= SP y decide si hay algo que rotar."""
    b.lt(d.SP, d.QD, d.LT, d.FL, d.FL2, d.FL3, d.WT)
    def malo():
        _abortar(b, d)
    def cabe():
        b.lt(d.QD, d.CTWO, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        _bifurca(b, d, d.LT, lambda: None, lambda: _roll_trabaja(b, d))
    _bifurca(b, d, d.LT, malo, cabe)


def _roll_trabaja(b, d):
    """Reduce j módulo n y ejecuta las rotaciones."""
    b.set(d.LB, 1)
    def reduce():
        b.lt(d.TMP3, d.QD, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        def para():
            b.clear(d.LB)
        def resta():
            b.sub_cell(d.TMP3, d.QD, d.WT)
        _bifurca(b, d, d.LT, para, resta)
    b.while_(d.LB, reduce)
    b.clear(d.TOT)
    b.clear(d.LC2)
    b.copy(d.QD, d.LC2, d.WT)
    def acumula():
        b.add(d.TOT, N)
        b.sub(d.LC2, 1)
    b.while_(d.LC2, acumula)
    b.clear(d.TMP5)
    b.copy(d.SNEXT, d.TMP5, d.WT)
    b.sub_cell(d.TMP5, d.TOT, d.WT)
    def vuelta():
        def izquierda():
            _rota_izq(b, d)
        def derecha():
            _rota_der(b, d)
        _bifurca(b, d, d.TMP4, izquierda, derecha)
        b.sub(d.TMP3, 1)
    b.while_(d.TMP3, vuelta)


def _rota_der(b, d):
    """Rotación positiva: la cima pasa al fondo del bloque de n."""
    b.clear(d.SRC)
    b.copy(d.SNEXT, d.SRC, d.WT)
    b.sub(d.SRC, N)
    _slot_a_reg(b, d, d.SRC, d.VTMP)
    b.clear(d.DST)
    b.copy(d.SNEXT, d.DST, d.WT)
    b.sub(d.DST, N)
    b.clear(d.SRC)
    b.copy(d.SNEXT, d.SRC, d.WT)
    b.sub(d.SRC, 2 * N)
    b.clear(d.LC2)
    b.copy(d.QD, d.LC2, d.WT)
    b.sub(d.LC2, 1)
    def desplaza():
        _copia_slot_avanza(b, d, d.SRC, d.DST)
        b.sub(d.SRC, 2 * N)
        b.sub(d.DST, 2 * N)
        b.sub(d.LC2, 1)
    b.while_(d.LC2, desplaza)
    _reg_a_slot(b, d, d.VTMP, d.TMP5)


def _rota_izq(b, d):
    """Rotación negativa: el fondo del bloque pasa a la cima."""
    _slot_a_reg(b, d, d.TMP5, d.VTMP)
    b.clear(d.DST)
    b.copy(d.TMP5, d.DST, d.WT)
    b.clear(d.SRC)
    b.copy(d.TMP5, d.SRC, d.WT)
    b.add(d.SRC, N)
    b.clear(d.LC2)
    b.copy(d.QD, d.LC2, d.WT)
    b.sub(d.LC2, 1)
    def desplaza():
        _copia_slot_avanza(b, d, d.SRC, d.DST)
        b.sub(d.LC2, 1)
    b.while_(d.LC2, desplaza)
    b.clear(d.LC3)
    b.copy(d.SNEXT, d.LC3, d.WT)
    b.sub(d.LC3, N)
    _reg_a_slot(b, d, d.VTMP, d.LC3)


def _h_count(b, d):
    """count: empuja la profundidad de la pila."""
    _cero_num(b, d.VR)
    b.clear(d.CNT)
    b.copy(d.SP, d.CNT, d.WT)
    def suma():
        _inc_entero(b, d, d.VR)
        b.sub(d.CNT, 1)
    b.while_(d.CNT, suma)
    _empujar_reg(b, d, d.VR)


def _h_imposible(b, d):
    """Operador no implementado: aborta la evaluación."""
    _abortar(b, d)


def _h_cvr(b, d):
    """cvr: identidad."""
    _h_copia_simple(b, d)


# ---------------------------------------------------------------------------
# Utilidades de coma fija para los handlers nuevos.
# ---------------------------------------------------------------------------

def _poner_const(b, d, reg, valor, f=None):
    """Inicializa reg (en runtime) con la constante decimal `valor` a escala f."""
    if f is None:
        f = F
    signo, digs = digitos.a_celdas(valor, D, f)
    b.set(reg, signo)
    for i in range(D):
        b.set(reg + 1 + i, digs[i])


def _cambia_escala(b, d, src, dst, fs, fd):
    """Convierte el número src (escala fs) a dst (escala fd), truncando."""
    _cero_num(b, dst)
    b.copy(src, dst, d.WT)
    if fd == fs:
        for i in range(D):
            b.copy(src + 1 + i, dst + 1 + i, d.WT)
    elif fd > fs:
        delta = fd - fs
        for i in range(D - delta):
            b.copy(src + 1 + i, dst + 1 + i + delta, d.WT)
    else:
        delta = fs - fd
        for i in range(D - delta):
            b.copy(src + 1 + i + delta, dst + 1 + i, d.WT)
    _normaliza_signo(b, d, dst)


def _suma_mag_pos(b, d, a, c, dst):
    """dst = |a| + |c| (ambos no negativos), con signo 0."""
    b.clear(dst)
    digitos.sumar_magnitud(b, a, c, dst, d.WORK, d=D)
    b.clear(dst)


def _resta_mag_pos(b, d, grande, pequeno, dst):
    """dst = |grande| - |pequeno|, exige grande >= pequeno >= 0."""
    b.clear(dst)
    digitos.restar_magnitud(b, grande, pequeno, dst, d.WORK, d=D)
    b.clear(dst)


def _copiar_signo(b, d, src, dst):
    """dst.signo = src.signo (limpia dst.signo antes)."""
    b.clear(dst)
    b.copy(src, dst, d.WT)


def _copia_flag(b, d, src, dst):
    """Copia un flag 0/1 entre celdas escalares (dst queda igual a src)."""
    b.clear(dst)
    b.copy(src, dst, d.WT)


def _poner_num_cero(b, d, reg):
    _cero_num(b, reg)


def _dobla_digito(b, d, celda, carry, tmp):
    """celda = 2*celda + carry (mod 10); nuevo carry = 1 si hubo acarreo."""
    b.clear(tmp)
    b.copy(celda, tmp, d.WT)
    b.copy(celda, tmp, d.WT)
    b.copy(carry, tmp, d.WT)
    b.clear(celda)
    b.copy(tmp, celda, d.WT)
    b.clear(tmp)
    b.lt(celda, d.CTEN, d.LT, d.FL, d.FL2, d.FL3, d.WT)
    def no_carry():
        b.clear(carry)
    def si_carry():
        b.sub(celda, 10)
        b.set(carry, 1)
    _bifurca(b, d, d.LT, no_carry, si_carry)


def _mitad_digito(b, d, celda, rem):
    """Divide un dígito decimal por 2 con resto rem (0/1), de más a menos."""
    # total = 10*rem + celda; q = total // 2; nuevo rem = total % 2
    tmp = d.AUX[18]
    q = d.AUX[19]
    flag = d.AUX[20]
    b.clear(tmp)
    b.copy(celda, tmp, d.WT)
    b.clear(flag)
    b.copy(rem, flag, d.WT)
    def pon_diez():
        b.add(tmp, 10)
    b.if_(flag, pon_diez)
    b.clear(q)
    b.set(d.LB, 1)
    def paso():
        b.lt(tmp, d.CTWO, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        def para():
            b.clear(d.LB)
        def resta():
            b.sub(tmp, 2)
            b.add(q, 1)
        _bifurca(b, d, d.LT, para, resta)
    b.while_(d.LB, paso)
    b.clear(celda)
    b.copy(q, celda, d.WT)
    b.clear(rem)
    b.copy(tmp, rem, d.WT)
    b.clear(q)
    b.clear(tmp)


def _mitad_guard(b, d, reg):
    """Divide in situ por 2 un número de escala FS_GUARD (truncando)."""
    rem = d.AUX[17]
    b.clear(rem)
    for i in range(D - 1, -1, -1):
        _mitad_digito(b, d, reg + 1 + i, rem)
    b.clear(rem)


def _raw_dobla(b, d):
    """Duplica in situ la tira RAW (13 dígitos decimales, little-endian)."""
    carry = d.AUX[21]
    b.clear(carry)
    for i in range(13):
        _dobla_digito(b, d, d.RAW + i, carry, d.AUX[22])
        # _dobla_digito deja carry nuevo; el acarreo que salga de RAW[12]
        # se pierde (el llamador ya satura por RAW[11] o RAW[12]).
    b.clear(carry)


FS6 = 6   # escala interna para sin/cos/atan/ln/log (2 enteros + 6 decimales)
FS7 = 7   # escala interna para exp (1 entero + 7 decimales)

# Constantes precalculadas a escala 6 (coeficientes de Taylor redondeados).
_C_PI_180_6 = '0.017453'
_SIN_A_6 = ('1.000000', '-0.166667', '0.008333', '-0.000198', '0.000000')
_COS_A_6 = ('1.000000', '-0.500000', '0.041667', '-0.001389', '0.000025')
_ATAN_C_6 = ('57.295780', '-19.098593', '11.459156', '-8.185111',
             '6.366198', '-5.208707', '4.407368')
_LN2_6 = '0.693147'
_LN10_6 = '2.302585'
_LOG10E_6 = '0.434294'
_THR_ATAN6 = '0.414214'
# Coeficientes de e^r en escala 7 (hasta r^8/8!).
_EXP_A_7 = ('1.0000000', '1.0000000', '0.5000000', '0.1666667',
            '0.0416667', '0.0083333', '0.0013889', '0.0001984',
            '0.0000248')
_LN2_7 = '0.6931472'


def _h_sqrt_fix(b, d):
    """Implementación alternativa no usada (reservada)."""
    raise AssertionError


def _h_copy_fix(b, d):
    """Comprobación de desbordamiento de pila antes de copiar."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)
        _pop(b, d)
        def con_n():
            # n = QD; exigir n <= SP y SP + n <= MAXP
            b.lt(d.SP, d.QD, d.LT, d.FL, d.FL2, d.FL3, d.WT)
            def malo():
                _abortar(b, d)
            def cabe():
                b.clear(d.TMP3)
                b.copy(d.SP, d.TMP3, d.WT)
                b.copy(d.QD, d.TMP3, d.WT)
                b.set(d.KC, MAXP)
                b.lt(d.KC, d.TMP3, d.LT, d.FL, d.FL2, d.FL3, d.WT)
                _bifurca(b, d, d.LT, malo, lambda: _copy_hace(b, d))
            _bifurca(b, d, d.LT, malo, cabe)
        _entero_pila(b, d, d.VA, d.QD, MAXP, con_n)
    _hay_pila(b, d, 1, cuerpo)


def _copy_hace(b, d):
    """Copia las n = QD cimas duplicándolas al final de la pila."""
    b.clear(d.TOT)
    b.clear(d.LC2)
    b.copy(d.QD, d.LC2, d.WT)
    def acumula():
        b.add(d.TOT, N)
        b.sub(d.LC2, 1)
    b.while_(d.LC2, acumula)
    b.clear(d.SRC)
    b.copy(d.SNEXT, d.SRC, d.WT)
    b.sub_cell(d.SRC, d.TOT, d.WT)
    b.clear(d.DST)
    b.copy(d.SNEXT, d.DST, d.WT)
    b.clear(d.LC2)
    b.copy(d.TOT, d.LC2, d.WT)
    def copia():
        _leer_pila(b, d, d.SRC, d.VAL)
        _escribir_pila(b, d, d.DST, d.VAL)
        b.add(d.SRC, 1)
        b.add(d.DST, 1)
        b.sub(d.LC2, 1)
    b.while_(d.LC2, copia)
    b.copy(d.TOT, d.SNEXT, d.WT)
    b.copy(d.QD, d.SP, d.WT)


def _h_roll_fix(b, d):
    """roll: a1..an n j -> rotación circular; reduce j mod n con presupuesto."""
    def cuerpo():
        _cargar(b, d, 0, d.VA)   # j
        _pop(b, d)
        _cargar(b, d, 0, d.VB)   # n
        _pop(b, d)
        _entero_pila(b, d, d.VB, d.QD, MAXP, lambda: _roll_con_n(b, d))
    _hay_pila(b, d, 2, cuerpo)


def _roll_con_n(b, d):
    """Con n = QD validado, comprueba pila, calcula j mod n y rota."""
    b.lt(d.SP, d.QD, d.LT, d.FL, d.FL2, d.FL3, d.WT)
    def malo():
        _abortar(b, d)
    def cabe():
        def no_op():
            pass
        def trabaja():
            # guardar n en AUX[0] porque _division_num usa QD como temporal
            b.clear(d.AUX[0])
            b.copy(d.QD, d.AUX[0], d.WT)
            # signo de j en AUX[1]
            b.clear(d.AUX[1])
            b.copy(d.VA, d.AUX[1], d.WT)
            _division_num(b, d, d.VA, d.VB, d.VR, 'mod')
            b.clear(d.QD)
            b.copy(d.AUX[0], d.QD, d.WT)
            # el resto puede ser negativo: extraer solo su magnitud (<= n-1)
            digitos.a_entero(b, d.VR, d.FL, d.TMP3, d.WORK, d=D, f=F,
                             modo='trunc')
            b.clear(d.FL)
            _roll_rota(b, d)
        b.lt(d.QD, d.CTWO, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        _bifurca(b, d, d.LT, no_op, trabaja)
    _bifurca(b, d, d.LT, malo, cabe)


def _roll_rota(b, d):
    """Con TMP3 = |j mod n| y AUX[1] = signo de j, aplica la rotación."""
    b.clear(d.TMP4)
    b.copy(d.AUX[1], d.TMP4, d.WT)
    _roll_aplica(b, d)


def _mod360_pos(b, d, reg, acc, tmp, c360):
    """reg = reg mod 360 (reg positivo, escala F); preserva la fracción."""
    for k in range(N):
        b.clear(acc + k)
    # reducir los 4 dígitos enteros (índices 7..4) exactamente, sin bucles
    # dependientes del valor.
    for pos in (7, 6, 5, 4):
        # acc = acc*10 (dígitos enteros en posiciones 4..7)
        for i in (7, 6, 5):
            b.clear(acc + 1 + i)
            b.copy(acc + 1 + i - 1, acc + 1 + i, d.WT)
        b.clear(acc + 1 + 4)
        b.copy(reg + 1 + pos, acc + 1 + 4, d.WT)
        b.set(d.LB, 1)
        def reduce():
            digitos.comparar(b, acc, c360, d.AUX[10], d.AUX[11],
                             d.WORK, d=D)
            def para():
                b.clear(d.LB)
            def resta():
                digitos.restar(b, acc, c360, tmp, d.WORK, d=D)
                _copia_num(b, d, tmp, acc)
            _bifurca(b, d, d.AUX[10], para, resta)
        b.while_(d.LB, reduce)
    for i in range(4, 8):
        b.clear(reg + 1 + i)
        b.copy(acc + 1 + i, reg + 1 + i, d.WT)
    b.clear(reg)


def _trig(b, d, es_cos):
    """Núcleo de sin/cos en grados: reducción exacta mod 360 y polinomio F6."""
    V = d.V
    A = d.AUX
    # valor absoluto en V[0] (T) y signo original en A[0]
    digitos.copiar(b, d.VA, V[0], d.WORK, d=D)
    b.clear(A[0])
    b.copy(d.VA, A[0], d.WT)
    b.clear(V[0])
    _poner_const(b, d, V[3], '360')
    _mod360_pos(b, d, V[0], V[1], V[2], V[3])
    if es_cos:
        # cos(x) = sin(|x|+90); sumar 90 mod 360 exacto
        _poner_const(b, d, V[4], '90')
        _suma_mag_pos(b, d, V[0], V[4], V[5])
        digitos.comparar(b, V[5], V[3], A[10], A[11], d.WORK, d=D)
        def queda():
            _copia_num(b, d, V[5], V[0])
        def resta360():
            _resta_mag_pos(b, d, V[5], V[3], V[0])
        _bifurca(b, d, A[10], queda, resta360)
    # T en V[0] esta en [0,360). Mapear a u en [0,90] y signo A[1].
    _poner_const(b, d, V[6], '180')
    _poner_const(b, d, V[7], '90')
    b.clear(A[1])
    digitos.comparar(b, V[0], V[6], A[10], A[11], d.WORK, d=D)
    def gt180():
        _resta_mag_pos(b, d, V[0], V[6], V[8])
        _copia_num(b, d, V[8], V[0])
        b.set(A[1], 1)
    def le180():
        pass
    _bifurca(b, d, A[11], gt180, le180)
    digitos.comparar(b, V[0], V[7], A[10], A[11], d.WORK, d=D)
    def gt90():
        _resta_mag_pos(b, d, V[6], V[0], V[8])
        _copia_num(b, d, V[8], V[0])
    def le90():
        pass
    _bifurca(b, d, A[11], gt90, le90)
    # plegar u a v en [0,45] y decidir si toca evaluar cos(v)
    _poner_const(b, d, V[6], '45')
    digitos.comparar(b, V[0], V[6], A[10], A[11], d.WORK, d=D)
    def gt45():
        _resta_mag_pos(b, d, V[7], V[0], V[8])
        _copia_num(b, d, V[8], V[0])
    def le45():
        pass
    _bifurca(b, d, A[11], gt45, le45)
    # Tanto sin como cos (este último ya transformado con +90) usan aqui
    # sin_unidad(u): si u>45 se evalúa cos(90-u), si no sin(u).
    b.clear(A[2])
    b.copy(A[11], A[2], d.WT)
    # v -> F6 (V[3]); rad = v*pi/180 (V[4]); r2 = rad^2 (V[5])
    u6 = V[3]
    rad = V[4]
    r2 = V[5]
    h = V[6]
    tmp = V[7]
    coef = V[8]
    res6 = V[9]
    _cambia_escala(b, d, V[0], u6, F, FS6)
    _poner_const(b, d, coef, _C_PI_180_6, f=FS6)
    _mul_num_f(b, d, u6, coef, rad, FS6)
    _mul_num_f(b, d, rad, rad, r2, FS6)
    # polinomio comun: H = A0 + r2*(A1 + r2*(A2 + r2*(A3 + r2*A4)))
    # sin: A4=0 y resultado rad*H; cos: resultado H.
    def carga_coef(dest, j):
        def pon_cos():
            _poner_const(b, d, dest, _COS_A_6[j], f=FS6)
        def pon_sin():
            _poner_const(b, d, dest, _SIN_A_6[j], f=FS6)
        _bifurca(b, d, A[2], pon_cos, pon_sin)
    carga_coef(h, 4)
    for j in (3, 2, 1, 0):
        _mul_num_f(b, d, h, r2, tmp, FS6)
        carga_coef(coef, j)
        digitos.sumar(b, tmp, coef, h, d.WORK, d=D)
    def usa_cos():
        _copia_num(b, d, h, res6)
    def usa_sin():
        _mul_num_f(b, d, rad, h, res6, FS6)
    _bifurca(b, d, A[2], usa_cos, usa_sin)
    _cambia_escala(b, d, res6, d.VR, FS6, F)
    # signo final: sin -> A[0] XOR A[1]; cos -> A[1]
    b.clear(A[3])
    b.copy(A[1], A[3], d.WT)
    if not es_cos:
        def invierte_si_neg():
            b.clear(A[3])
            b.set(A[5], 1)
            def era_uno():
                b.clear(A[5])
            _if_nonzero(b, d, A[1], era_uno)
            b.copy(A[5], A[3], d.WT)
            b.clear(A[5])
        _if_nonzero(b, d, A[0], invierte_si_neg)
    b.clear(d.VR)
    b.copy(A[3], d.VR, d.WT)
    _normaliza_signo(b, d, d.VR)


def _h_sin(b, d):
    """sin en grados (polinomio F6; error < 0.001)."""
    _h_unaria(b, d, lambda: _trig(b, d, False))


def _h_cos(b, d):
    """cos en grados (polinomio F6; error < 0.001)."""
    _h_unaria(b, d, lambda: _trig(b, d, True))


def _atan_general(b, d):
    """atan2(num=VA, den=VB) con ambos distintos de cero; resultado en VR."""
    V = d.V
    A = d.AUX
    # |num| -> V[0], |den| -> V[1]; signos en A[2], A[3]
    digitos.copiar(b, d.VA, V[0], d.WORK, d=D)
    b.clear(V[0])
    digitos.copiar(b, d.VB, V[1], d.WORK, d=D)
    b.clear(V[1])
    b.clear(A[2])
    b.copy(d.VA, A[2], d.WT)
    b.clear(A[3])
    b.copy(d.VB, A[3], d.WT)
    # num_mayor = |num| > |den|
    digitos.comparar_magnitud(b, V[0], V[1], A[10], A[11], d.WORK, d=D)
    b.clear(A[4])
    b.copy(A[11], A[4], d.WT)
    def num_mayor():
        _copia_num(b, d, V[1], V[2])
        _copia_num(b, d, V[0], V[3])
    def num_no_mayor():
        _copia_num(b, d, V[0], V[2])
        _copia_num(b, d, V[1], V[3])
    _bifurca(b, d, A[4], num_mayor, num_no_mayor)
    # Dos pasadas de una unica división (código emitido una vez):
    #   1) T = small/big  (escala F6)
    #   2) U = (1-T)/(1+T) (escala F6)
    _poner_const(b, d, V[7], '1.000000', f=FS6)
    b.set(A[5], 2)   # pasadas restantes
    b.set(A[6], 1)   # primera pasada
    def cuerpo_pasada():
        def prepara_segunda():
            _resta_mag_pos(b, d, V[7], V[4], V[2])
            _suma_mag_pos(b, d, V[7], V[4], V[3])
        _bifurca(b, d, A[6], lambda: None, prepara_segunda)
        _division_num(b, d, V[2], V[3], V[8], 'div', f=FS6)
        def fin_primera():
            _copia_num(b, d, V[8], V[4])
            b.clear(A[6])
        def fin_segunda():
            _copia_num(b, d, V[8], V[5])
        _bifurca(b, d, A[6], fin_primera, fin_segunda)
        b.sub(A[5], 1)
    b.while_(A[5], cuerpo_pasada)
    # refinement flag: T > 0.414214
    _poner_const(b, d, V[7], _THR_ATAN6, f=FS6)
    digitos.comparar(b, V[4], V[7], A[10], A[11], d.WORK, d=D)
    b.clear(A[7])
    b.copy(A[11], A[7], d.WT)
    # V[9] = U si hay refinamiento, si no T
    def usa_U():
        _copia_num(b, d, V[5], V[9])
    def usa_T():
        _copia_num(b, d, V[4], V[9])
    _bifurca(b, d, A[7], usa_U, usa_T)
    # polinomio atan(u) en grados, F6
    u2 = V[11]
    h = V[10]
    tmp = V[0]
    coef = V[1]
    _mul_num_f(b, d, V[9], V[9], u2, FS6)
    _poner_const(b, d, h, _ATAN_C_6[6], f=FS6)
    for j in (5, 4, 3, 2, 1, 0):
        _mul_num_f(b, d, h, u2, tmp, FS6)
        _poner_const(b, d, coef, _ATAN_C_6[j], f=FS6)
        digitos.sumar(b, tmp, coef, h, d.WORK, d=D)
    res6 = V[6]
    _mul_num_f(b, d, V[9], h, res6, FS6)
    # theta = 45 - res6 si refine, si no res6 (V[1])
    _poner_const(b, d, V[0], '45.000000', f=FS6)
    def refine_resta():
        _resta_mag_pos(b, d, V[0], res6, V[1])
    def refine_copia():
        _copia_num(b, d, res6, V[1])
    _bifurca(b, d, A[7], refine_resta, refine_copia)
    # orientacion: si |num|>|den|, theta = 90 - theta
    _poner_const(b, d, V[0], '90.000000', f=FS6)
    def orient_resta():
        _resta_mag_pos(b, d, V[0], V[1], V[2])
    def orient_copia():
        _copia_num(b, d, V[1], V[2])
    _bifurca(b, d, A[4], orient_resta, orient_copia)
    theta_n = V[3]
    _cambia_escala(b, d, V[2], theta_n, FS6, F)
    # cuadrantes en F4 normal
    _poner_const(b, d, V[4], '180')
    _poner_const(b, d, V[5], '360')
    def sx0():
        def sy0():
            _copia_num(b, d, theta_n, d.VR)
        def sy1():
            _resta_mag_pos(b, d, V[4], theta_n, d.VR)
        _bifurca(b, d, A[3], sy1, sy0)
    def sx1():
        def sy0():
            _resta_mag_pos(b, d, V[5], theta_n, d.VR)
        def sy1():
            _suma_mag_pos(b, d, V[4], theta_n, d.VR)
        _bifurca(b, d, A[3], sy1, sy0)
    _bifurca(b, d, A[2], sx1, sx0)


def _h_atan(b, d):
    """atan(num den) en grados [0,360), como atan2(num, den) % 360."""
    def fn():
        A = d.AUX
        _num_es_cero(b, d, d.VA, A[0])
        _num_es_cero(b, d, d.VB, A[1])
        def num_cero():
            def den_neg():
                _poner_const(b, d, d.VR, '180')
            def den_no():
                _cero_num(b, d.VR)
            _bifurca(b, d, d.VB, den_neg, den_no)
        def num_no_cero():
            def den_cero():
                def num_neg():
                    _poner_const(b, d, d.VR, '270')
                def num_pos():
                    _poner_const(b, d, d.VR, '90')
                _bifurca(b, d, d.VA, num_neg, num_pos)
            def den_no_cero():
                _atan_general(b, d)
            _bifurca(b, d, A[1], den_cero, den_no_cero)
        _bifurca(b, d, A[0], num_cero, num_no_cero)
    _h_binaria(b, d, fn)


_EXP_EVEN_7 = ('1.0000000', '0.5000000', '0.0416667', '0.0013889',
               '0.0000248')
_EXP_ODD_7 = ('1.0000000', '0.1666667', '0.0083333', '0.0001984')


def _exp_calcula(b, d):
    """e^VA a escala F7 interno y escala F normal al final."""
    A = d.AUX
    V = d.V
    # p = x * 1.4427 (F4); k = trunc(p) -> signo A[0], magnitud A[1]
    _poner_const(b, d, V[0], '1.4427')
    _mul_num_f(b, d, d.VA, V[0], V[1], F)
    digitos.a_entero(b, V[1], A[0], A[1], d.WORK, d=D, f=F, modo='trunc')
    # x_guard (F7) en V[2], ln2_guard en V[4], r_guard en V[3]
    _cambia_escala(b, d, d.VA, V[2], F, FS7)
    _poner_const(b, d, V[4], _LN2_7, f=FS7)
    _copia_num(b, d, V[2], V[3])
    b.clear(A[2])
    b.copy(A[1], A[2], d.WT)
    def una_resta():
        digitos.restar(b, V[3], V[4], V[5], d.WORK, d=D)
        _copia_num(b, d, V[5], V[3])
    def una_suma():
        digitos.sumar(b, V[3], V[4], V[5], d.WORK, d=D)
        _copia_num(b, d, V[5], V[3])
    def ajusta_r():
        _bifurca(b, d, A[0], una_suma, una_resta)
        b.sub(A[2], 1)
    b.while_(A[2], ajusta_r)
    # r2 = r^2 (positivo) en V[5]
    r2 = V[5]
    _mul_num_f(b, d, V[3], V[3], r2, FS7)
    h = V[6]
    tmp = V[7]
    coef = V[8]
    # E(r2) = 1 + r2/2! + r4/4! + r6/6! + r8/8!
    _poner_const(b, d, h, _EXP_EVEN_7[4], f=FS7)
    for j in (3, 2, 1, 0):
        _mul_num_f(b, d, h, r2, tmp, FS7)
        _poner_const(b, d, coef, _EXP_EVEN_7[j], f=FS7)
        _suma_mag_pos(b, d, tmp, coef, h)
    even = V[9]
    _copia_num(b, d, h, even)
    # O(r2) = 1 + r2/3! + r4/5! + r6/7!
    _poner_const(b, d, h, _EXP_ODD_7[3], f=FS7)
    for j in (2, 1, 0):
        _mul_num_f(b, d, h, r2, tmp, FS7)
        _poner_const(b, d, coef, _EXP_ODD_7[j], f=FS7)
        _suma_mag_pos(b, d, tmp, coef, h)
    prod = V[10]
    _mul_num_f(b, d, V[3], h, prod, FS7)
    resg = V[6]
    digitos.sumar(b, even, prod, resg, d.WORK, d=D)
    # escalar por 2^k
    def escala_pos():
        RAW = d.RAW
        for i in range(13):
            b.clear(RAW + i)
        for i in range(D):
            b.copy(resg + 1 + i, RAW + i, d.WT)
        b.clear(A[2])
        b.copy(A[1], A[2], d.WT)
        def dobla():
            _raw_dobla(b, d)
            b.sub(A[2], 1)
        b.while_(A[2], dobla)
        b.clear(A[5])
        b.copy(RAW + 11, A[5], d.WT)
        b.copy(RAW + 12, A[5], d.WT)
        b.is_nonzero(A[5], A[6], d.WT)
        def normal():
            b.clear(d.VR)
            for i in range(D):
                b.clear(d.VR + 1 + i)
                b.copy(RAW + 3 + i, d.VR + 1 + i, d.WT)
            _normaliza_signo(b, d, d.VR)
        def satura():
            _poner_const(b, d, d.VR, '9999.9999')
        _bifurca(b, d, A[6], satura, normal)
        b.clear(A[5])
        b.clear(A[6])
    def escala_neg():
        b.clear(A[2])
        b.copy(A[1], A[2], d.WT)
        def mitad():
            _mitad_guard(b, d, resg)
            b.sub(A[2], 1)
        b.while_(A[2], mitad)
        _cambia_escala(b, d, resg, d.VR, FS7, F)
    _bifurca(b, d, A[0], escala_neg, escala_pos)


def _h_exp(b, d):
    """exp(x): satura a 9999.9999 arriba, 0 por debajo de ~e^-9.21."""
    def fn():
        A = d.AUX
        _poner_const(b, d, V0 := d.V[0], '9.2104')
        digitos.comparar(b, d.VA, V0, A[10], A[11], d.WORK, d=D)
        _poner_const(b, d, d.V[1], '-9.2104')
        digitos.comparar(b, d.VA, d.V[1], A[12], A[13], d.WORK, d=D)
        def satura():
            _poner_const(b, d, d.VR, '9999.9999')
        def cero():
            _cero_num(b, d.VR)
        def calcula():
            _exp_calcula(b, d)
        _bifurca(b, d, A[11], satura,
                 lambda: _bifurca(b, d, A[12], cero, calcula))
    _h_unaria(b, d, fn)


_LN_COEF_6 = ('1.000000', '0.333333', '0.200000', '0.142857', '0.111111',
              '0.090909')


def _ln_core(b, d, es_log):
    """Núcleo de ln/log para x>0; deja el resultado en VR."""
    A = d.AUX
    V = d.V
    m = V[0]
    # HIDX = mayor índice de dígito no nulo de |x| (VA positivo); A[1]
    b.clear(A[1])
    for i in range(D):
        def pon_i(i=i):
            b.set(A[1], i)
        _if_nonzero(b, d, d.VA + 1 + i, pon_i)
    # Construir m_dec = x / 10^(h-4) en escala F6 (V[0]), y fijar EMAG
    # (A[2]) y ESIGN (A[3]) del exponente decimal e = h-4.
    b.clear(A[2])
    b.clear(A[3])
    b.clear(A[23])
    for hv in range(8):
        def caso(hv=hv):
            for k in range(N):
                b.clear(m + k)
            delta = 6 - hv if hv <= 6 else -1
            for i in range(D):
                tgt = i + delta
                if 0 <= tgt < D:
                    b.copy(d.VA + 1 + i, m + 1 + tgt, d.WT)
            e = hv - 4
            b.set(A[2], abs(e))
            b.set(A[3], 1 if e < 0 else 0)
        def prueba(hv=hv, caso=caso):
            b.eq_char(A[1], hv, A[5], A[23], A[22])
            _if_nonzero(b, d, A[5], caso)
        prueba()
    # Normalizar m a [1,2) dividiendo por 2 (c en A[4]); division exacta en F6
    _poner_const(b, d, V[1], '2.000000', f=FS6)
    b.clear(A[4])
    b.set(d.LB, 1)
    qtmp = V[2]
    def normaliza():
        digitos.comparar(b, m, V[1], A[10], A[11], d.WORK, d=D)
        def para():
            b.clear(d.LB)
        def parte():
            digitos.dividir_entero(b, m, 2, qtmp, d.WORK, d=D)
            _copia_num(b, d, qtmp, m)
            b.add(A[4], 1)
        _bifurca(b, d, A[10], para, parte)
    b.while_(d.LB, normaliza)
    # u = (m-1)/(m+1) en F6
    _poner_const(b, d, V[3], '1.000000', f=FS6)
    num = V[4]
    den = V[5]
    u = V[6]
    _resta_mag_pos(b, d, m, V[3], num)
    _suma_mag_pos(b, d, m, V[3], den)
    _division_num(b, d, num, den, u, 'div', f=FS6)
    # ln(m) = 2u * (1 + u2/3 + u4/5 + ... + u10/11)
    u2 = V[7]
    h = V[8]
    tmp = V[9]
    coef = V[10]
    two_u = V[11]
    _mul_num_f(b, d, u, u, u2, FS6)
    _poner_const(b, d, h, _LN_COEF_6[5], f=FS6)
    for j in (4, 3, 2, 1, 0):
        _mul_num_f(b, d, h, u2, tmp, FS6)
        _poner_const(b, d, coef, _LN_COEF_6[j], f=FS6)
        _suma_mag_pos(b, d, tmp, coef, h)
    _copia_num(b, d, u, tmp)
    _suma_mag_pos(b, d, u, tmp, two_u)
    lnm = V[4]
    _mul_num_f(b, d, two_u, h, lnm, FS6)
    # e*ln10 + c*ln2 con sumas repetidas (|e|<=4, c<=3)
    const_ln10 = V[5]
    acc_e = V[2]
    tmp2 = V[3]
    _poner_const(b, d, const_ln10, _LN10_6, f=FS6)
    _cero_num(b, acc_e)
    b.clear(A[6])
    b.copy(A[2], A[6], d.WT)
    def suma_e():
        _suma_mag_pos(b, d, acc_e, const_ln10, tmp2)
        _copia_num(b, d, tmp2, acc_e)
        b.sub(A[6], 1)
    b.while_(A[6], suma_e)
    const_ln2 = V[6]
    acc_c = V[7]
    _poner_const(b, d, const_ln2, _LN2_6, f=FS6)
    _cero_num(b, acc_c)
    b.clear(A[6])
    b.copy(A[4], A[6], d.WT)
    def suma_c():
        _suma_mag_pos(b, d, acc_c, const_ln2, tmp2)
        _copia_num(b, d, tmp2, acc_c)
        b.sub(A[6], 1)
    b.while_(A[6], suma_c)
    signed_e = V[8]
    def aplica_neg():
        digitos.negar(b, acc_e, signed_e, d.WORK, d=D)
    def aplica_pos():
        _copia_num(b, d, acc_e, signed_e)
    _bifurca(b, d, A[3], aplica_neg, aplica_pos)
    total1 = V[9]
    total2 = V[10]
    digitos.sumar(b, lnm, signed_e, total1, d.WORK, d=D)
    digitos.sumar(b, total1, acc_c, total2, d.WORK, d=D)
    final6 = V[11]
    if es_log:
        _poner_const(b, d, V[1], _LOG10E_6, f=FS6)
        _mul_num_f(b, d, total2, V[1], final6, FS6)
    else:
        _copia_num(b, d, total2, final6)
    _cambia_escala(b, d, final6, d.VR, FS6, F)


def _h_ln(b, d):
    """ln(x): x<=0 da 0 (convención del proyecto)."""
    def fn():
        A = d.AUX
        _num_es_cero(b, d, d.VA, A[0])
        def cero():
            _cero_num(b, d.VR)
        def no_cero():
            def calcula():
                _ln_core(b, d, False)
            _bifurca(b, d, A[0], cero, calcula)
        _bifurca(b, d, d.VA, cero, no_cero)
    _h_unaria(b, d, fn)


def _h_log(b, d):
    """log10(x): x<=0 da 0 (convención del proyecto)."""
    def fn():
        A = d.AUX
        _num_es_cero(b, d, d.VA, A[0])
        def cero():
            _cero_num(b, d.VR)
        def no_cero():
            def calcula():
                _ln_core(b, d, True)
            _bifurca(b, d, A[0], cero, calcula)
        _bifurca(b, d, d.VA, cero, no_cero)
    _h_unaria(b, d, fn)


def _handlers(d):
    """Mapa opcode -> emisor de su rama."""
    h = {}
    h[LIT] = lambda b: _h_lit(b, d)
    h[2] = lambda b: _h_add(b, d)
    h[3] = lambda b: _h_sub(b, d)
    h[4] = lambda b: _h_mul(b, d)
    h[5] = lambda b: _h_div(b, d)
    h[6] = lambda b: _h_idiv(b, d)
    h[7] = lambda b: _h_mod(b, d)
    h[8] = lambda b: _h_neg(b, d)
    h[9] = lambda b: _h_abs(b, d)
    h[10] = lambda b: _h_sqrt(b, d)
    h[11] = lambda b: _h_sin(b, d)
    h[12] = lambda b: _h_cos(b, d)
    h[13] = lambda b: _h_atan(b, d)
    h[14] = lambda b: _h_exp(b, d)
    h[15] = lambda b: _h_ln(b, d)
    h[16] = lambda b: _h_log(b, d)
    h[17] = lambda b: _h_ceil(b, d)
    h[18] = lambda b: _h_floor(b, d)
    h[19] = lambda b: _h_round(b, d)
    h[20] = lambda b: _h_trunc(b, d)
    h[21] = lambda b: _h_trunc(b, d)
    h[22] = lambda b: _h_cvr(b, d)
    h[23] = lambda b: _relacion(b, d, 'eq')
    h[24] = lambda b: _relacion(b, d, 'ne')
    h[25] = lambda b: _relacion(b, d, 'gt')
    h[26] = lambda b: _relacion(b, d, 'ge')
    h[27] = lambda b: _relacion(b, d, 'lt')
    h[28] = lambda b: _relacion(b, d, 'le')
    h[29] = lambda b: _h_bool(b, d, 'and')
    h[30] = lambda b: _h_bool(b, d, 'or')
    h[31] = lambda b: _h_not(b, d)
    h[32] = lambda b: _h_bool(b, d, 'xor')
    h[33] = lambda b: _h_const_bool(b, d, 1)
    h[34] = lambda b: _h_const_bool(b, d, 0)
    h[35] = lambda b: _h_if(b, d)
    h[36] = lambda b: _h_jmp(b, d)
    h[37] = lambda b: _h_rep_init(b, d)
    h[38] = lambda b: _h_rep_end(b, d)
    h[39] = lambda b: _h_dup(b, d)
    h[40] = lambda b: _h_exch(b, d)
    h[41] = lambda b: _h_pop(b, d)
    h[42] = lambda b: _h_copy_fix(b, d)
    h[43] = lambda b: _h_index(b, d)
    h[44] = lambda b: _h_roll_fix(b, d)
    h[45] = lambda b: _h_count(b, d)
    return h


def opcodes_usados(celdas):
    """Conjunto de opcodes que aparecen en un bytecode válido.

    Recorre [opcode, operandos...] saltando el literal LIT (N celdas) y los
    destinos de IF/JMP/REP_INIT; así los dígitos de un literal no se
    confunden con opcodes. Sirve para emitir solo las ramas que el programa
    puede ejecutar (ver `solo_usados`).
    """
    usados = set()
    i = 0
    n = len(celdas)
    while 0 <= i < n:
        op = celdas[i]
        usados.add(op)
        if op == FIN:
            break
        if op == LIT:
            i += N + 1
        elif op in (IF, JMP, REP_INIT):
            i += 2
        else:
            i += 1
    return usados


def emitir_interprete(b, disp, n_entradas, presupuesto=PRESUPUESTO,
                      opcodes=None):
    """Emite el intérprete sobre un BF con programa y entradas puestos.

    Con `opcodes=None` emite las ramas de los 45 opcodes (intérprete fijo e
    independiente del programa). Si se pasa un conjunto de opcodes (p. ej.
    `opcodes_usados(celdas)`), solo emite esas ramas: el BF resultante es
    mucho menor, aunque su código ya depende del programa.
    """
    d = disp
    _ini_constantes(b, d)
    for celda in (d.PC, d.IDX, d.IDX2, d.CNT, d.CNT2, d.VAL, d.VAL2, d.OP,
                  d.TGT, d.QD, d.LB, d.LT, d.FL, d.FL2, d.FL3, d.DEC,
                  d.BORROW, d.OVF, d.ESCERO, d.KC, d.WT, d.TMPI, d.WT2,
                  d.FLZ, d.CARRY, d.RSP, d.ABORTO, d.SRC, d.DST, d.TOT,
                  d.TMP3, d.TMP4, d.TMP5, d.TMP6, d.LC1, d.LC2, d.LC3):
        b.clear(celda)
    for k in range(N):
        b.clear(d.RES + k)
        b.clear(d.VA + k)
        b.clear(d.VB + k)
        b.clear(d.VR + k)
        b.clear(d.VTMP + k)
        b.clear(d.VX + k)
        for v in d.V:
            b.clear(v + k)
    for k in range(2 * D + 1):
        b.clear(d.PROD + k)
    for k in range(D + 1):
        b.clear(d.REM + k)
    for k in range(48):
        b.clear(d.WORK + k)
    for k in range(13):
        b.clear(d.RAW + k)
    for c in d.AUX:
        b.clear(c)
    b.set(d.SP, n_entradas)
    b.set(d.SNEXT, n_entradas * N)
    b.set(d.PASOS, presupuesto)
    b.set(d.CORRIENDO, 1)
    handlers = _handlers(d)
    if opcodes is not None:
        filtrados = set(opcodes)
        handlers = {k: v for k, v in handlers.items() if k in filtrados}

    def rama(ops):
        if not ops:
            return
        if len(ops) == 1:
            handlers[ops[0]](b)
            return
        mid = len(ops) // 2
        piv = ops[mid]
        b.set(d.KC, piv)
        b.lt(d.OP, d.KC, d.LT, d.FL, d.FL2, d.FL3, d.WT)
        b.clear(d.FL)
        b.copy(d.LT, d.FL, d.WT)
        b.clear(d.FL2)
        b.not_(d.LT, d.FL2, d.WT)
        b.if_(d.FL, lambda: rama(ops[:mid]))
        b.if_(d.FL2, lambda: rama(ops[mid:]))

    opcodes = sorted(handlers)

    def bucle():
        _if_zero(b, d, d.PASOS, lambda: _abortar(b, d))
        b.sub(d.PASOS, 1)
        b.clear(d.IDX)
        b.copy(d.PC, d.IDX, d.WT)
        _leer_prog(b, d, d.IDX, d.OP)
        _if_zero(b, d, d.OP, lambda: b.clear(d.CORRIENDO))
        f = d.par_br()[0]
        b.clear(f)
        b.copy(d.CORRIENDO, f, d.WT)
        def ejecuta():
            b.add(d.PC, 1)
            rama(opcodes)
        b.if_(f, ejecuta)

    b.while_(d.CORRIENDO, bucle)
    b.clear(d.FL)
    b.copy(d.SP, d.FL, d.WT)
    def hay_resultado():
        _cargar(b, d, 0, d.RES)
    def vacio():
        _cero_num(b, d.RES)
    _bifurca(b, d, d.FL, hay_resultado, vacio)


def construir(b, disp, texto, entradas=(), presupuesto=PRESUPUESTO,
              solo_usados=True):
    """Escribe programa y entradas y emite el intérprete.

    Por defecto `solo_usados=True` emite sólo las ramas de los opcodes que
    contiene el bytecode (BF pequeño y compilación rápida). Con
    `solo_usados=False` se emite el intérprete completo de tamaño fijo.
    """
    celdas = codificar_programa(texto)
    poner_programa(b, disp, celdas)
    n = poner_entradas(b, disp, entradas)
    ops = opcodes_usados(celdas) if solo_usados else None
    emitir_interprete(b, disp, n, presupuesto, opcodes=ops)
    return celdas


def construir_tokens(b, disp, tokens, entradas=(), presupuesto=PRESUPUESTO,
                     solo_usados=True):
    """Como `construir`, pero los tokens llegan en runtime (str/bytes/iterador).

    Es el punto de entrada para conectar FunctionType 4 de sombreados PDF
    (`sombreado.py` / `int_sombreado`) con su flujo de tokens: acepta un
    iterador de cadenas ('{', '}', números, operadores), un str o bytes.
    Devuelve las celdas de bytecode puestas en `disp`.
    """
    celdas = codificar_tokens(tokens)
    poner_programa(b, disp, celdas)
    n = poner_entradas(b, disp, entradas)
    ops = opcodes_usados(celdas) if solo_usados else None
    emitir_interprete(b, disp, n, presupuesto, opcodes=ops)
    return celdas


# ---------------------------------------------------------------------------
# Intérprete de referencia en Python (misma representación fija D=8,F=4,
# pila MAXP, marcos MAXR, presupuesto y ABORTO que el intérprete BF).
# ---------------------------------------------------------------------------

SCALE = 10 ** F
MAG_UNIDADES = 10 ** D - 1
MAX_REAL = Decimal(MAG_UNIDADES) / Decimal(SCALE)


def _clamp_u(u):
    if u > MAG_UNIDADES:
        return MAG_UNIDADES
    if u < -MAG_UNIDADES:
        return -MAG_UNIDADES
    return u


def _dec_a_unidades(valor):
    if isinstance(valor, (tuple, list)) and len(valor) == 2:
        signo, digs = valor
        mag = 0
        for i in range(D - 1, -1, -1):
            mag = mag * 10 + int(digs[i])
        return -mag if signo else mag
    signo, digs = digitos.a_celdas(valor, D, F)
    mag = 0
    for i in range(D - 1, -1, -1):
        mag = mag * 10 + int(digs[i])
    return -mag if signo else mag


def _unidades_a_dec(u):
    return Decimal(u) / Decimal(SCALE)


def _float_a_unidades(val):
    if val != val:  # NaN
        return 0
    if val == float('inf'):
        return MAG_UNIDADES
    if val == float('-inf'):
        return -MAG_UNIDADES
    try:
        d = Decimal(repr(float(val))) * SCALE
        u = int(d.to_integral_value(rounding=ROUND_HALF_EVEN))
    except Exception:
        return 0
    return _clamp_u(u)


def _int_trunc_u(u):
    """Trunca hacia cero un valor en unidades y lo devuelve como entero Python."""
    if u >= 0:
        return u // SCALE
    return -((-u) // SCALE)


class ResultadoReferencia:
    """Resultado de `ejecutar_referencia` (aborto, pila y cima)."""

    def __init__(self, aborto, pila, pasos, motivo=''):
        self.aborto = bool(aborto)
        self.pila = list(pila)
        self.pasos = pasos
        self.motivo = motivo
        self.sp = len(pila)
        self.res_unidades = pila[-1] if pila else 0
        self.res = _unidades_a_dec(self.res_unidades)

    def __repr__(self):
        return ('ResultadoReferencia(aborto=%r, sp=%d, res=%s, pasos=%d, '
                'motivo=%r)' % (self.aborto, self.sp, self.res, self.pasos,
                                self.motivo))


def _a_celdas(fuente):
    if isinstance(fuente, (str, bytes, bytearray)):
        return codificar_programa(fuente)
    if isinstance(fuente, (list, tuple)) and all(
            isinstance(x, int) for x in fuente):
        return list(fuente)
    if isinstance(fuente, dict) or hasattr(fuente, 'texto'):
        return codificar_tokens(tokens_de_sombreado(fuente))
    return codificar_tokens(fuente)


def ejecutar_referencia(fuente, entradas=(), presupuesto=PRESUPUESTO):
    """Ejecuta un Type4 con la semántica del intérprete BF (sin emitir BF).

    Misma representación de punto fijo (signo + 8 dígitos, F=4), pila de 16,
    repeat anidado de 4, un paso por instrucción y aborto limpio al agotar
    presupuesto o ante underflow/overflow/errores de pila. Las funciones
    transcendentales usan math en Python (resultado ideal redondeado al
    último dígito) para comparar con el BF con una tolerancia.
    """
    celdas = _a_celdas(fuente)
    pila = [_dec_a_unidades(v) for v in entradas]
    if len(pila) > MAXP:
        return ResultadoReferencia(True, pila, 0, 'más de MAXP entradas')
    marcos = []
    pc = 0
    pasos = 0
    aborto = False
    motivo = ''

    def push(u):
        nonlocal aborto, motivo
        if len(pila) >= MAXP:
            aborto = True
            motivo = 'overflow de pila'
            return False
        pila.append(_clamp_u(u))
        return True

    def pop():
        nonlocal aborto, motivo
        if not pila:
            aborto = True
            motivo = 'underflow de pila'
            return None
        return pila.pop()

    def binaria(a, c, op):
        if op == 'add':
            return _clamp_u(a + c)
        if op == 'sub':
            return _clamp_u(a - c)
        if op == 'mul':
            q = (abs(a) * abs(c)) // SCALE
            return _clamp_u(-q if (a < 0) != (c < 0) else q)
        if op == 'div':
            if c == 0:
                return 0
            q = (abs(a) * SCALE) // abs(c)
            return _clamp_u(-q if (a < 0) != (c < 0) else q)
        if op == 'idiv':
            if c == 0:
                return 0
            q = abs(a) // abs(c)
            if (a < 0) != (c < 0):
                q = -q
            return _clamp_u(q * SCALE)
        if op == 'mod':
            if c == 0:
                return 0
            q = abs(a) // abs(c)
            if (a < 0) != (c < 0):
                q = -q
            return _clamp_u(a - q * c)
        if op in ('eq', 'ne', 'gt', 'ge', 'lt', 'le'):
            res = {'eq': a == c, 'ne': a != c, 'gt': a > c, 'ge': a >= c,
                   'lt': a < c, 'le': a <= c}[op]
            return SCALE if res else 0
        if op in ('and', 'or', 'xor'):
            x = a != 0
            y = c != 0
            res = (x and y) if op == 'and' else ((x or y) if op == 'or' else (x != y))
            return SCALE if res else 0
        raise ValueError(op)

    try:
        while True:
            if pasos >= presupuesto:
                aborto = True
                motivo = 'presupuesto de %d pasos agotado' % presupuesto
                break
            if not (0 <= pc < len(celdas)):
                aborto = True
                motivo = 'PC fuera de programa'
                break
            pasos += 1
            op = celdas[pc]
            if op == FIN:
                break
            pc += 1
            if op == LIT:
                if pc + N > len(celdas):
                    aborto = True
                    motivo = 'literal truncado'
                    break
                signo = celdas[pc]
                mag = 0
                for i in range(D - 1, -1, -1):
                    mag = mag * 10 + celdas[pc + 1 + i]
                if not push(-mag if signo else mag):
                    break
                pc += N
                continue
            if op == IF:
                if pc >= len(celdas):
                    aborto = True
                    motivo = 'IF truncado'
                    break
                cond = pop()
                if cond is None:
                    break
                tgt = celdas[pc]
                pc = pc + 1 if cond != 0 else tgt
                continue
            if op == JMP:
                if pc >= len(celdas):
                    aborto = True
                    motivo = 'JMP truncado'
                    break
                pc = celdas[pc]
                continue
            if op == REP_INIT:
                if pc >= len(celdas):
                    aborto = True
                    motivo = 'REP_INIT truncado'
                    break
                tgt = celdas[pc]
                n = pop()
                if n is None:
                    break
                veces = _int_trunc_u(n)
                if veces <= 0:
                    pc = tgt
                else:
                    if len(marcos) >= MAXR:
                        aborto = True
                        motivo = 'repeat anidado demasiado profundo'
                        break
                    marcos.append([veces, pc + 1])
                    pc += 1
                continue
            if op == REP_END:
                if not marcos:
                    aborto = True
                    motivo = 'REP_END sin repeat'
                    break
                marcos[-1][0] -= 1
                if marcos[-1][0] == 0:
                    marcos.pop()
                else:
                    pc = marcos[-1][1]
                continue
            # operadores
            if op in (2, 3, 4, 5, 6, 7, 23, 24, 25, 26, 27, 28, 29, 30, 32):
                if len(pila) < 2:
                    aborto = True
                    motivo = 'underflow de pila'
                    break
                b_ = pop()
                a_ = pop()
                nombre = {2: 'add', 3: 'sub', 4: 'mul', 5: 'div', 6: 'idiv',
                          7: 'mod', 23: 'eq', 24: 'ne', 25: 'gt', 26: 'ge',
                          27: 'lt', 28: 'le', 29: 'and', 30: 'or',
                          32: 'xor'}[op]
                if not push(binaria(a_, b_, nombre)):
                    break
                continue
            if op in (8, 9, 10, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 31, 33, 34, 45):
                if op in (33, 34):
                    if not push(SCALE if op == 33 else 0):
                        break
                    continue
                if op == 45:  # count
                    if not push(len(pila) * SCALE):
                        break
                    continue
                a_ = pop()
                if a_ is None:
                    break
                if op == 8:
                    r = _clamp_u(-a_)
                elif op == 9:
                    r = abs(a_)
                elif op == 10:
                    r = 0 if a_ <= 0 else min(MAG_UNIDADES,
                                             math.isqrt(a_ * SCALE))
                elif op == 11:
                    r = _float_a_unidades(math.sin(math.radians(a_ / SCALE)))
                elif op == 12:
                    r = _float_a_unidades(math.cos(math.radians(a_ / SCALE)))
                elif op == 14:
                    x = a_ / SCALE
                    try:
                        val = math.exp(x)
                    except OverflowError:
                        val = float('inf')
                    r = _float_a_unidades(val)
                elif op == 15:
                    r = 0 if a_ <= 0 else _float_a_unidades(math.log(a_ / SCALE))
                elif op == 16:
                    r = 0 if a_ <= 0 else _float_a_unidades(math.log10(a_ / SCALE))
                elif op == 17:  # ceiling
                    r = _clamp_u(-((-a_) // SCALE) * SCALE)
                elif op == 18:  # floor
                    r = _clamp_u((a_ // SCALE) * SCALE)
                elif op == 19:  # round = floor(x+0.5)
                    r = _clamp_u((( _clamp_u(a_ + SCALE // 2)) // SCALE) * SCALE)
                elif op in (20, 21):
                    q = abs(a_) // SCALE
                    r = -q * SCALE if a_ < 0 else q * SCALE
                elif op == 22:
                    r = a_
                elif op == 31:
                    r = SCALE if a_ == 0 else 0
                else:
                    aborto = True
                    motivo = 'opcode desconocido %d' % op
                    break
                if not push(r):
                    break
                continue
            if op == 13:  # atan (num den -> grados [0,360))
                if len(pila) < 2:
                    aborto = True
                    motivo = 'underflow de pila'
                    break
                den = pop()
                num = pop()
                if num == 0 and den == 0:
                    r = 0
                else:
                    ang = math.degrees(math.atan2(num / SCALE, den / SCALE)) % 360.0
                    r = _float_a_unidades(ang)
                if not push(r):
                    break
                continue
            if op == 35:  # ya tratado como IF
                continue
            if op == 36:
                continue
            if op == 39:  # dup
                if not pila:
                    aborto = True
                    motivo = 'dup con pila vacía'
                    break
                if not push(pila[-1]):
                    break
                continue
            if op == 40:  # exch
                if len(pila) < 2:
                    aborto = True
                    motivo = 'exch underflow'
                    break
                pila[-1], pila[-2] = pila[-2], pila[-1]
                continue
            if op == 41:  # pop
                if pop() is None:
                    break
                continue
            if op == 42:  # copy
                n = pop()
                if n is None:
                    break
                k = _int_trunc_u(n)
                if k < 0 or k > MAXP or len(pila) < k or len(pila) + k > MAXP:
                    aborto = True
                    motivo = 'copy fuera de pila'
                    break
                if k:
                    pila.extend(pila[-k:])
                continue
            if op == 43:  # index
                n = pop()
                if n is None:
                    break
                k = _int_trunc_u(n)
                if k < 0 or k > MAXP or len(pila) < k + 1 or len(pila) >= MAXP:
                    aborto = True
                    motivo = 'index fuera de pila'
                    break
                if not push(pila[-1 - k]):
                    break
                continue
            if op == 44:  # roll
                if len(pila) < 2:
                    aborto = True
                    motivo = 'underflow de pila'
                    break
                j = pop()
                n = pop()
                k = _int_trunc_u(n)
                if k < 0 or k > MAXP or len(pila) < k:
                    aborto = True
                    motivo = 'roll fuera de pila'
                    break
                if k >= 2:
                    t = _int_trunc_u(j)
                    seg = pila[-k:]
                    if t >= 0:
                        r = t % k
                        if r:
                            pila[-k:] = seg[-r:] + seg[:-r]
                    else:
                        r = (-t) % k
                        if r:
                            pila[-k:] = seg[r:] + seg[:r]
                continue
            aborto = True
            motivo = 'opcode no implementado %d' % op
            break
    except Exception as exc:  # errores limpios, nunca propagar
        aborto = True
        motivo = 'error: %s' % exc
    return ResultadoReferencia(aborto, pila, pasos, motivo)


def evaluar_referencia(fuente, entradas=(), presupuesto=PRESUPUESTO):
    """Devuelve la cima (Decimal) del resultado, o Decimal(0) si aborta."""
    r = ejecutar_referencia(fuente, entradas, presupuesto)
    return r.res if not r.aborto else Decimal(0)


# ---------------------------------------------------------------------------
# API de conexión con FunctionType 4 de sombreados PDF (sombreado.py /
# int_sombreado): la función puede llegar como texto, bytes, objeto con
# `.texto` (p. ej. FuncionPDF) o iterador de tokens en runtime.
# ---------------------------------------------------------------------------

def tokens_de_sombreado(funcion):
    """Extrae el flujo de tokens de una función Type 4 de sombreado.

    Acepta str/bytes, iterable de tokens, dict con `_texto`/`texto`/`_datos`/
    `_stream` (ya resueltos), o un objeto con atributo `.texto`.
    """
    if isinstance(funcion, (str, bytes, bytearray)):
        return tokenizar(funcion, MAX_TOKENS)
    if isinstance(funcion, dict):
        for clave in ('_texto', 'texto', '_datos', '_stream', 'Text'):
            if clave in funcion and funcion[clave] is not None:
                return tokens_de_sombreado(funcion[clave])
        raise ValueError('diccionario de sombreado sin texto Type 4')
    if hasattr(funcion, 'texto'):
        return tokens_de_sombreado(funcion.texto)
    return iter(funcion)


class SombreadoTipo4:
    """Función Type 4 lista para un sombreado: compila tokens/bytes a celdas.

    `SombreadoTipo4(funcion, presupuesto=...)` acepta lo mismo que
    `tokens_de_sombreado`. Si el texto supera los límites genéricos de
    recursos (MAX_TEXTO/MAX_TOKENS/MAXPC), `compatible` es False y `motivo`
    explica el rechazo sin lanzar en el constructor, para poder omitir la
    función limpiamente en un documento con recursos insuficientes.
    `evaluar(entradas)` usa el intérprete de referencia; `emitir_bf(b, ...)`
    emite el intérprete BF sobre la disposición dada y devuelve la
    `Disposicion`.
    """

    def __init__(self, funcion, presupuesto=PRESUPUESTO):
        self.presupuesto = int(presupuesto)
        self.celdas = None
        self.compatible = False
        self.motivo = ''
        try:
            texto = funcion
            if isinstance(funcion, dict):
                for clave in ('_texto', 'texto', '_datos', '_stream', 'Text'):
                    if clave in funcion and funcion[clave] is not None:
                        texto = funcion[clave]
                        break
            elif hasattr(funcion, 'texto'):
                texto = funcion.texto
            if isinstance(texto, (str, bytes, bytearray)):
                if isinstance(texto, (bytes, bytearray)):
                    texto = bytes(texto).decode('latin-1')
                if len(texto) > MAX_TEXTO:
                    raise ProgramaDemasiadoGrande(
                        'texto de %d bytes > %d' % (len(texto), MAX_TEXTO))
                self.celdas = codificar_tokens(tokenizar(texto, MAX_TOKENS))
            else:
                self.celdas = codificar_tokens(texto)
            self.compatible = True
        except ProgramaDemasiadoGrande as exc:
            self.motivo = str(exc)
        except Exception as exc:
            self.motivo = str(exc)

    def evaluar(self, entradas=(), presupuesto=None):
        if not self.compatible:
            return ResultadoReferencia(True, [], 0, self.motivo)
        return ejecutar_referencia(self.celdas, entradas,
                                   self.presupuesto if presupuesto is None
                                   else presupuesto)

    def emitir_bf(self, b, entradas=(), disposicion=None, solo_usados=True):
        if not self.compatible:
            raise ProgramaDemasiadoGrande(self.motivo or 'Type 4 no válido')
        disp = disposicion if disposicion is not None else Disposicion()
        poner_programa(b, disp, self.celdas)
        n = poner_entradas(b, disp, entradas)
        ops = opcodes_usados(self.celdas) if solo_usados else None
        emitir_interprete(b, disp, n, self.presupuesto, opcodes=ops)
        return disp


def preparar_sombreado(funcion, presupuesto=PRESUPUESTO):
    """Atajo: devuelve un `SombreadoTipo4` para la función de sombreado."""
    return SombreadoTipo4(funcion, presupuesto)


def emitir_sombreado_bf(b, funcion, entradas=(0.0, 0.0),
                        presupuesto=PRESUPUESTO, disposicion=None,
                        solo_usados=True):
    """Conecta una función Type 4 de sombreado y emite su intérprete BF.

    Devuelve la `Disposicion` (con ABORTO, SP y RES). Lanza
    `ProgramaDemasiadoGrande` si el texto o sus tokens no son válidos/caben.
    """
    prog = funcion if isinstance(funcion, SombreadoTipo4) else \
        SombreadoTipo4(funcion, presupuesto)
    return prog.emitir_bf(b, entradas, disposicion, solo_usados)


def compatible_tipo4_tokens(tokens, max_pasos=PRESUPUESTO):
    """Comprueba en tiempo acotado si un flujo de tokens cabe en el intérprete."""
    prog = SombreadoTipo4(tokens, max_pasos)
    return {'compatible': prog.compatible, 'motivo': prog.motivo,
            'celdas': 0 if prog.celdas is None else len(prog.celdas),
            'presupuesto': int(max_pasos)}
