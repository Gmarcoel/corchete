"""Llamadas a subprogramas en Brainfuck estándar.

Brainfuck no tiene llamadas: lo que se usa en 500 sitios se escribe 500 veces.
Aquí cada subprograma se escribe una sola vez, al final, y todo va en un bucle:

    mientras VIVO:  si toca el principal: principal
                    si toca f: f

Para llamar, el programa apunta por dónde va, sale de todos los bloques que
rodean la llamada y deja el turno a `f`.  Cuando le vuelve a tocar, entra por
los mismos bloques hasta ese punto y sigue.  Solo cambian los bloques que
tienen dentro alguna llamada, que se conocen por una pasada previa (`Apunta`)
con las mismas opciones que la que escribe.

Un subprograma no puede llamarse a sí mismo, ni directa ni indirectamente.  Se
le pasan los datos en celdas fijas y puede pisar las mismas que pisaría si
estuviera escrito en el sitio."""

from bfasm import BF

BASE = 510_000      # celdas lógicas
HONDO = 96          # bloques con llamadas, uno dentro de otro
FIJAS = ('CORRE',   # 1: marcha normal
         'VUELVE',  # 1: entrando hacia la llamada que se hizo
         'SALE',    # 1: saliendo de los bloques para que se atienda
         'PARADO',  # VUELVE o SALE
         'GUARDA', 'T', 'U', 'Z', 'AQUI', 'IBA', 'TURNO')
MARCOS = 11        # el principal y los subprogramas
CELDAS = 1 + MARCOS * (len(FIJAS) + MARCOS + 2 * HONDO)


class _Marco:
    """Celdas de un programa: el principal o un subprograma"""
    def __init__(self, base, i):
        p = base + 1 + i * (CELDAS // MARCOS)
        for n in FIJAS:
            setattr(self, n, p)
            p += 1
        self.LLAMO = [p + k for k in range(MARCOS)]     # quién espera la vuelta
        p += MARCOS
        self.HIJO = [p + k for k in range(HONDO)]       # por qué bloque se iba
        self.COND = [p + HONDO + k for k in range(HONDO)]   # y su condición
        self.i = i


class _Seca(BF):
    """No escribe nada; cuenta los corchetes que no son de while_ ni if_"""
    abiertos = 0

    def emit(self, s):
        if '[' in s or ']' in s:
            self.abiertos += s.count('[') - s.count(']')

    raw = _append_code = emit


class Apunta:
    """Pasada previa: qué bloques contienen llamadas y quién llama a quién"""
    def __init__(self, **opciones):
        self.b = _Seca(**opciones)
        self.b.llamadas = self
        self.n = 0
        self.plan = set()
        self.cuantas = 0
        self.cuerpos = {}
        self.llaman = {}
        self.actual = None

    def empieza(self, addr):
        self.n += 1
        return self.n - 1, self.cuantas

    def acaba(self, addr, marca, si):
        if self.cuantas != marca[1]:
            self.plan.add(marca[0])

    def llama(self, nombre, cuerpo):
        assert self.b.abiertos == 0, (
            'llamada dentro de un bucle escrito a mano', nombre)
        self.cuantas += 1
        self.cuerpos.setdefault(nombre, cuerpo)
        self.llaman.setdefault(nombre, set()).add(self.actual)

    def programa(self, principal):
        principal(self.b)
        hechos = []
        while len(hechos) < len(self.cuerpos):
            for nombre in list(self.cuerpos):
                if nombre not in hechos:
                    hechos.append(nombre)
                    self.actual = nombre
                    self.cuerpos[nombre]()
        self.orden = hechos
        assert len(hechos) < MARCOS, hechos
        quedan = set(hechos)
        while quedan:           # siempre hay uno al que no llama ninguno
            libres = {n for n in quedan if not self.llaman[n] & quedan}
            assert libres, ('se llaman en círculo', quedan)
            quedan -= libres


class Llamadas:
    """Escribe el programa según lo que vio `Apunta`"""
    def __init__(self, b, apunta):
        self.b = b
        b.llamadas = self
        self.ap = apunta
        self.plan = apunta.plan
        self.n = 0
        self.VIVO = BASE
        self.marcos = {n: _Marco(BASE, i)
                       for i, n in enumerate([None] + apunta.orden)}
        self.cuerpos = {}
        self.m = None
        self.hijos = []         # bloques con llamadas ya escritos, por nivel

    # --- piezas ---
    def _mueve(self, de, *a):
        """Suma `de` a las otras y la deja a 0"""
        b = self.b
        b.at(de)
        b.emit('[-')
        for x in a:
            b.at(x)
            b.emit('+')
        b.at(de)
        b.emit(']')

    def _abre(self, cel):
        self.b.at(cel)
        self.b.emit('[')

    def _cierra(self, cel):
        """Fin de lo que solo se hace si la bandera `cel` vale 1; la conserva"""
        b, m = self.b, self.m
        b.at(cel)
        b.emit('-')
        b.at(m.T)
        b.emit('+')
        b.at(cel)
        b.emit(']')
        self._mueve(m.T, cel)

    def _si(self, cel, cuerpo):
        self._abre(cel)
        cuerpo()
        self._cierra(cel)

    def _es_este(self, nivel, cuerpo):
        """Volviendo: cuerpo() si se había salido por este bloque del nivel"""
        b, m = self.b, self.m
        h = m.HIJO[nivel]
        b.at(h)
        b.emit('-')
        b.at(m.Z)
        b.emit('+')
        self._mueve(h, m.U)
        b.at(m.U)
        b.emit('[-')
        b.at(h)
        b.emit('+')
        b.at(m.Z)
        b.emit('[-]')
        b.at(m.U)
        b.emit(']')
        b.at(m.Z)
        b.emit('[-')
        cuerpo()
        b.at(m.Z)
        b.emit(']')

    # --- lo que usan BF.while_ y BF.if_ ---
    def empieza(self, addr):
        """Principio de un bloque; None si dentro no hay llamadas"""
        i = self.n
        self.n += 1
        if i not in self.plan:
            return None
        b, m = self.b, self.m
        nivel = len(self.hijos) - 1
        self.hijos[-1] += 1
        k = self.hijos[-1]
        self._cierra(m.CORRE)

        def antes():
            # aparta la condición: solo se entra en el bloque por donde se iba
            self._mueve(addr, m.GUARDA)

            def entra():
                b.at(m.GUARDA)
                b.emit('[-]')
                b.at(addr)
                b.emit('+')
            self._si(m.VUELVE, lambda: self._es_este(nivel, entra))
        self._si(m.PARADO, antes)
        b.at(addr)
        b.emit('[')

        def repone():
            b.at(addr)
            b.emit('[-]')
            self._mueve(m.COND[nivel], addr)
        self._si(m.VUELVE, repone)
        self.hijos.append(0)
        self._abre(m.CORRE)
        return k

    def acaba(self, addr, k, si):
        b, m = self.b, self.m
        self._cierra(m.CORRE)
        self.hijos.pop()
        nivel = len(self.hijos) - 1

        def sale():
            self._mueve(addr, m.COND[nivel])
            b.at(m.HIJO[nivel])
            b.emit('+' * k)
        self._si(m.SALE, sale)
        b.at(addr)
        b.emit('[-]]' if si else ']')
        self._si(m.PARADO, lambda: self._mueve(m.GUARDA, addr))
        self._abre(m.CORRE)

    def llama(self, nombre, cuerpo):
        b, m, f = self.b, self.m, self.marcos[nombre]
        assert not b._tmp_usados, 'temporal vivo durante una llamada'
        self.cuerpos.setdefault(nombre, cuerpo)
        nivel = len(self.hijos) - 1
        self.hijos[-1] += 1
        self._cierra(m.CORRE)

        def aqui():
            b.at(m.AQUI)
            b.emit('+')
        self._si(m.VUELVE, lambda: self._es_este(nivel, aqui))
        self._mueve(m.CORRE, m.IBA)
        b.at(m.AQUI)
        b.emit('[-')
        for x, s in ((m.VUELVE, '-'), (m.PARADO, '-'), (m.CORRE, '+')):
            b.at(x)
            b.emit(s)
        b.at(m.AQUI)
        b.emit(']')
        b.at(m.IBA)
        b.emit('[-')
        for x, s in ((m.PARADO, '+'), (m.SALE, '+'), (f.TURNO, '+'),
                     (f.LLAMO[m.i], '+'), (m.HIJO[nivel], '+' * self.hijos[-1])):
            b.at(x)
            b.emit(s)
        b.at(m.IBA)
        b.emit(']')
        self._abre(m.CORRE)

    def _programa(self, m, cuerpo, acaba):
        b = self.b
        self.m = m
        self.hijos = [0]
        b.at(m.TURNO)
        b.emit('[')
        self._abre(m.CORRE)
        cuerpo()
        self._cierra(m.CORRE)
        self._si(m.CORRE, acaba)
        self._mueve(m.SALE, m.VUELVE)
        b.at(m.TURNO)
        b.emit('[-]]')

    def programa(self, principal):
        b = self.b
        for x in ([self.VIVO, self.marcos[None].TURNO]
                  + [m.CORRE for m in self.marcos.values()]):
            b.at(x)
            b.emit('+')
        b.at(self.VIVO)
        b.emit('[')

        def fin():
            b.at(self.VIVO)
            b.emit('-')
        self._programa(self.marcos[None], lambda: principal(b), fin)
        for nombre in self.ap.orden:
            f = self.marcos[nombre]

            def vuelve():
                for q, m in self.marcos.items():
                    if q in self.ap.llaman[nombre]:
                        self._mueve(f.LLAMO[m.i], m.TURNO)
            self._programa(f, self.cuerpos[nombre], vuelve)
        b.at(self.VIVO)
        b.emit(']')
        assert self.n == self.ap.n, ('las pasadas no coinciden', self.n, self.ap.n)
