"""Emisor de Brainfuck estándar, sin marcas, con expresiones sobre celdas.

Todo lo que sale de aquí da el mismo resultado en cualquier intérprete de celdas
de 64 bits.  `c/bf2c.c` baja a una instrucción de C los cinco núcleos de abajo
porque compara la secuencia ENTERA; si algo no encaja, lo ejecuta tal cual.

Las celdas forman un bloque compacto que empieza en 0 (la posición real la pone
quien lo incruste, y tiene que ser FASE módulo salto.S) y detrás va una única
arena T0 D0 T1 D1 ...: el carril T queda siempre a cero, que es lo que hace
correcto el acceso indexado.  Las celdas esquivan el carril de `salto.py`.

Los valores son enteros sin signo.  Una resta que baje de cero envuelve, y
aunque el resultado sigue siendo correcto un intérprete tarda 2**64 pasos en
vaciar la celda: el código que use el módulo debe evitarlo.
"""

import salto

# marco x y e z, puntero en e: x = x < y; y = e = z = 0
NUC_MENOR = '[-]>[-]<<<[->>+<[->-]>[-<<[-]>>>]<<<]>[[-]<+>]<'
# marco n d e z w r q, puntero en e: q = n / d, r = n % d, d -= r, n = 0
NUC_DIV = ('[-]>[-]>[-]>[-]>[-]<<<<<<'
           '[->->+>>>+<<<<[>->]>[->>>[-<<<<+>>>>]>+<<]<<<<]')
# marco a b o t, puntero en o: o = a * b, a = t = 0
NUC_MUL = '[-]>[-]<<<[->[->+>+<<]>>[-<<+>>]<<<]'
# arena, puntero en T0: T0 = D[T0]  /  D[T0] = T1, T0 = T1 = 0
NUC_LEE = '[-[->>+<<]+>>]>[-<+>>+<]>[-<+>]<<<<[->>[-<<+>>]<<<<]>>'
NUC_ESCRIBE = '[->>[->>+<<]<<[->>+<<]+>>]>[-]>[-<+>]<<<<[-<<]>>'

MARCO = 8            # celdas 0..7: marco de los núcleos
TRASVASE = 8         # celda auxiliar de las copias
N_TEMP = 40
ESCALARES = TRASVASE + 1 + N_TEMP
FASE = 4             # así el marco cae entero entre dos huecos del carril
assert salto.esquiva(2 + TRASVASE) == FASE + TRASVASE


def sitio(n):
    """Celda n del bloque, contada desde su principio."""
    return salto.esquiva(n + 2) - FASE


class Ex:
    """Nodo de expresión.  op: k constante, c celda, + - * / % < ld"""
    __slots__ = ('op', 'a', 'b')

    def __init__(self, op, a, b=None):
        self.op, self.a, self.b = op, a, b

    def __add__(self, o): return Ex('+', self, ex(o))
    def __radd__(self, o): return Ex('+', ex(o), self)
    def __sub__(self, o): return Ex('-', self, ex(o))
    def __rsub__(self, o): return Ex('-', ex(o), self)
    def __mul__(self, o): return Ex('*', self, ex(o))
    __rmul__ = __mul__
    def __floordiv__(self, o): return Ex('/', self, ex(o))
    def __mod__(self, o): return Ex('%', self, ex(o))
    def __lt__(self, o): return Ex('<', self, ex(o))
    def __gt__(self, o): return Ex('<', ex(o), self)
    def __le__(self, o): return 1 - (ex(o) < self)
    def __ge__(self, o): return 1 - (self < ex(o))


def ex(v):
    return v if isinstance(v, Ex) else Ex('k', v)


def igual(a, b):
    a, b = ex(a), ex(b)
    return 1 - ((a < b) + (b < a))


SUELO = 64 * salto.S + FASE     # para `salto`, que solo mira la fase


class Emisor:
    def __init__(self, nombres):
        self.out = []
        self.pos = 0
        self.dir = {}
        for n in nombres:
            assert n not in self.dir and not hasattr(type(self), n), n
            self.dir[n] = sitio(ESCALARES + len(self.dir))
        # T_-1 (arena-2) y arena-1 quedan reservadas y a cero
        self.arena = sitio(ESCALARES + len(self.dir)) // 2 * 2 + 3
        assert not set(self.dir) & set(self.__dict__), 'nombre reservado'
        self.libres = [sitio(n) for n in range(ESCALARES - 1, TRASVASE, -1)]
        self.evita = ((SUELO + self.arena - 2, SUELO + self.arena + 4),)

    def __getattr__(self, n):
        d = self.__dict__.get('dir', {})
        if n in d:
            return Ex('c', d[n])
        raise AttributeError(n)

    def celda(self, n):
        return self.dir[n]

    def texto(self):
        self.at(0)
        return ''.join(self.out)

    # --- órdenes sueltas ---
    def emit(self, s):
        self.out.append(s)

    def at(self, a):
        if a != self.pos:
            self.out.append(salto.salto(SUELO + self.pos, SUELO + a, self.evita))
        self.pos = a

    def limpia(self, a):
        self.at(a)
        self.emit('[-]')

    def suma_k(self, a, k):
        if k < 0:
            self.at(a)
            if -k < 40:
                self.emit('-' * -k)
                return
            t = self.toma()
            self.constante(t, -k)
            self.mueve(t, a, -1)
            self.suelta(t)
            return
        if k < 40:
            self.at(a)
            self.emit('+' * k)
            return
        t = self.toma()
        self.constante(t, k)
        self.mueve(t, a)
        self.suelta(t)

    def constante(self, a, k):
        """a = k, por cifras decimales; necesita TRASVASE a cero."""
        assert k >= 0 and a != TRASVASE
        self.limpia(a)
        cifras = str(k) if k >= 40 else None
        if cifras is None:
            self.emit('+' * k)
            return
        self.emit('+' * int(cifras[0]))
        for ch in cifras[1:]:
            self.mueve(a, TRASVASE, 10)
            self.mueve(TRASVASE, a)
            self.at(a)
            self.emit('+' * int(ch))

    def mueve(self, src, dst, coef=1):
        """dst += coef * src; src = 0"""
        self.at(src)
        self.emit('[-')
        self.at(dst)
        self.emit('+' * coef if coef > 0 else '-' * -coef)
        self.at(src)
        self.emit(']')

    def copia_suma(self, src, dst, coef=1):
        """dst += coef * src; conserva src"""
        assert src != dst
        self.at(src)
        self.emit('[-')
        self.at(dst)
        self.emit('+' * coef if coef > 0 else '-' * -coef)
        self.at(TRASVASE)
        self.emit('+')
        self.at(src)
        self.emit(']')
        self.mueve(TRASVASE, src)

    # --- temporales ---
    def toma(self):
        return self.libres.pop()

    def suelta(self, t):
        self.libres.append(t)

    # --- expresiones ---
    def _suma_ex(self, e, d, signo):
        """d += signo * e"""
        if e.op == 'k':
            self.suma_k(d, signo * e.a)
        elif e.op == 'c' and e.a != d:
            self.copia_suma(e.a, d, signo)
        else:
            t = self.toma()
            self._eval(e, t)
            self.mueve(t, d, signo)
            self.suelta(t)

    def _eval(self, e, d):
        """d = e; d no puede aparecer dentro de e"""
        op = e.op
        if op == 'k':
            self.constante(d, e.a)
        elif op == 'c':
            self.limpia(d)
            self.copia_suma(e.a, d)
        elif op in '+-':
            self._eval(e.a, d)
            self._suma_ex(e.b, d, 1 if op == '+' else -1)
        elif op == '*':
            a, b = e.a, e.b
            if a.op == 'k':
                a, b = b, a
            if b.op == 'k' and 0 <= b.a <= 64:
                t = self.toma()
                self._eval(a, t)
                self.limpia(d)
                if b.a:
                    self.mueve(t, d, b.a)
                else:
                    self.limpia(t)
                self.suelta(t)
                return
            self._al_marco(a, b)
            self.at(2)
            self.emit(NUC_MUL)
            self.pos = 0
            self.limpia(1)
            self.limpia(d)
            self.mueve(2, d)
        elif op in '/%':
            self._al_marco(e.a, e.b)
            self.at(2)
            self.emit(NUC_DIV)
            self.pos = 0
            self.limpia(1)
            bueno, otro = (6, 5) if op == '/' else (5, 6)
            self.limpia(d)
            self.mueve(bueno, d)
            self.limpia(otro)
        elif op == '<':
            self._al_marco(e.a, e.b)
            self.at(2)
            self.emit(NUC_MENOR)
            self.pos = 0
            self.limpia(d)
            self.mueve(0, d)
        elif op == 'ld':
            t = self.toma()
            self._eval(e.a, t)
            self.mueve(t, self.arena)
            self.suelta(t)
            self.at(self.arena)
            self.emit(NUC_LEE)
            self.limpia(d)
            self.mueve(self.arena, d)
        else:
            raise ValueError(op)

    def _al_marco(self, a, b):
        ta = tb = None
        if a.op not in 'kc':
            ta = self.toma()
            self._eval(a, ta)
        if b.op not in 'kc':
            tb = self.toma()
            self._eval(b, tb)
        for e, t, m in ((a, ta, 0), (b, tb, 1)):
            if t is None:
                self._eval(e, m)
            else:
                self.limpia(m)
                self.mueve(t, m)
                self.suelta(t)

    @staticmethod
    def _usa(e, d):
        if not isinstance(e, Ex) or e.op == 'k':
            return False
        if e.op == 'c':
            return e.a == d
        return Emisor._usa(e.a, d) or Emisor._usa(e.b, d)

    # --- sentencias ---
    def pon(self, nombre, e):
        d = self.dir[nombre]
        e = ex(e)
        # x = x + e  /  x = x - e
        if (e.op in '+-' and e.a.op == 'c' and e.a.a == d
                and not self._usa(e.b, d)):
            self._suma_ex(e.b, d, 1 if e.op == '+' else -1)
            return
        if self._usa(e, d):
            t = self.toma()
            self._eval(e, t)
            self.limpia(d)
            self.mueve(t, d)
            self.suelta(t)
        else:
            self._eval(e, d)

    def lee(self, i):
        return Ex('ld', ex(i))

    def escribe(self, i, v):
        ti, tv = self.toma(), self.toma()
        self._eval(ex(i), ti)
        self._eval(ex(v), tv)
        self.mueve(ti, self.arena)
        self.mueve(tv, self.arena + 2)
        self.suelta(tv)
        self.suelta(ti)
        self.at(self.arena)
        self.emit(NUC_ESCRIBE)

    def si(self, cond, cuerpo, si_no=None):
        t = self.toma()
        self._eval(ex(cond), t)
        u = None
        if si_no is not None:
            u = self.toma()
            self.limpia(u)
            self.emit('+')
        self.at(t)
        self.emit('[[-]')
        if u is not None:
            self.at(u)
            self.emit('-')
        cuerpo()
        self.at(t)
        self.emit(']')
        if u is not None:
            self.suelta(t)      # ya vale 0
            self.at(u)
            self.emit('[-')
            si_no()
            self.at(u)
            self.emit(']')
            self.suelta(u)
        else:
            self.suelta(t)

    def mientras(self, cond, cuerpo):
        t = self.toma()
        self._eval(ex(cond), t)
        self.at(t)
        self.emit('[')
        cuerpo()
        self._eval(ex(cond), t)
        self.at(t)
        self.emit(']')
        self.suelta(t)

    def saca(self, e):
        t = self.toma()
        self._eval(ex(e), t)
        self.at(t)
        self.emit('.[-]')
        self.suelta(t)

    def mete(self, nombre):
        self.at(self.dir[nombre])
        self.emit(',')
