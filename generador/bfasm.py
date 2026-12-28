"""Ensamblador de macros para Brainfuck.

Brainfuck puro solo tiene ocho órdenes y un puntero. Escribir a mano un lector de PDF
sería inviable, así que este módulo genera el .bf a partir de macros con celdas
nombradas. El resultado sigue siendo Brainfuck estándar: no hay extensiones.

Convenciones:
  - Celdas de 64 bits sin signo (envuelven módulo 2^64), como en el
    runtime generado por bf2c.py.
  - El puntero se mueve con > y <; el ensamblador lleva la cuenta de dónde está.
  - Las macros dejan el puntero donde les apetece; la siguiente macro siempre
    llama a `at()` antes de tocar nada.
  - Las celdas SCRATCH y SCRATCH2 son temporales y deben valer 0 entre macros.

Las macros destructivas lo dicen en el nombre o en el comentario. `if_` consume
la celda de condición (la pone a 0 después del cuerpo), así que el cuerpo no debe
escribir en ella.
"""

import bisect

import salto

SCRATCH = 0
SCRATCH2 = 1

_MAX_RUN = 2048
_RUNS = {c: tuple(c * i for i in range(_MAX_RUN + 1)) for c in '+-<>'}


def _run(c, n):
    if n <= _MAX_RUN:
        return _RUNS[c][n]
    return c * n


class FaltaCeldaLayout(KeyError):
    """El mapa de layout cacheado no contiene una celda positiva nueva."""


class BF:
    def __init__(self, mapa=None, solo=False, arena=None, lineal=None,
                 lineal_fis=None, regiones=None, reserva_pos=None):
        self.code = []
        self._buf = []
        self._buf_len = 0
        self._stream = None
        self.pos = 0
        self.hueco = False
        self.mapa = mapa
        self.solo = solo
        self.arena = arena
        # regiones: lista de (log_base, fis_base, paso, log_fin|None) con
        # direccionamiento lineal propio (p. ej. buffers directos y el
        # framebuffer empaquetado de cobertura.py/trazo.py).  Es compatible
        # con la arena de paso 2 y la región lineal de formularios.
        self.regiones = list(regiones) if regiones else []
        self._region_cache = {}
        self.mapeables = []
        # (base_fisica, cantidad) de huecos para celdas positivas nuevas.
        self._reserva_pos = reserva_pos
        self._reserva_usados = 0
        # primera de las siete celdas de trabajo de `arit_puro.py`
        self.marco_arit = None
        self.nuevos_pos = []
        # Región lineal opcional (dirección física == lógica a partir de
        # `lineal`).  La usan las tablas y cachés contiguas de formularios y
        # contenidos de Form XObjects, que necesitan direccionamiento
        # indexado directo con el dialecto de indice.py.
        self.lineal = lineal
        # Bloque físico opcional donde se traduce la región lineal (si es
        # None, la dirección física coincide con la lógica, como en la
        # disposición final del lector).
        self.lineal_fis = lineal_fis
        # subprogramas (llamadas.py)
        self.llamadas = None
        self.trans = {}
        self.prev = None
        self.n_tmp = 0
        # Piscina de temporales para emisión con mapa compacto: si el mapa
        # trae solo los slots negativos -1..-K (mapa runtime de layout),
        # reutilizamos esos K huecos físicos (los mismos huecos de scratch
        # que el solver de layout eligió repartidos por la cinta), eligiendo
        # en cada macro el más cercano a sus operandos.
        self._tmp_pool = 0
        self._tmp_fis = []
        self._tmp_near = None
        self._tmp_usados = set()
        if mapa is not None and not solo:
            neg = [-k for k in mapa if k < 0]
            if neg:
                mx = max(neg)
                if 1 <= mx <= 4096 and len(neg) == mx:
                    fis = []
                    for i in range(1, mx + 1):
                        try:
                            fis.append((mapa[-i], i))
                        except KeyError:
                            fis = []
                            break
                    if fis:
                        fis.sort()
                        self._tmp_pool = mx
                        self._tmp_fis = fis
                        maxp = fis[-1][0]
                        if maxp <= 2_000_000:
                            near = [0] * (maxp + 1)
                            k = 0
                            n = len(fis)
                            for q in range(maxp + 1):
                                while (k + 1 < n and
                                       abs(fis[k + 1][0] - q) <=
                                       abs(fis[k][0] - q)):
                                    k += 1
                                near[q] = fis[k][1]
                            self._tmp_near = near

    def _soltar_temporal(self, t):
        if self._tmp_pool and t is not None and t < 0:
            slot = -t
            if slot <= self._tmp_pool:
                self._tmp_usados.discard(slot)

    def nuevo_temporal(self, a=None, b=None):
        """Reserva una celda temporal para una macro autónoma.

        Con la piscina runtime de layout elige el hueco de scratch más
        cercano a los operandos (`a`, `b`) que no esté ocupado por una macro
        externa anidada. Sin piscina reserva una dirección lógica nueva.
        """
        if self._tmp_pool:
            if a is None and b is None:
                obj = self.pos
            else:
                try:
                    pa = self._fis(a) if a is not None else None
                    pb = self._fis(b) if b is not None else None
                    if pa is not None and pb is not None:
                        obj = (pa + pb) // 2
                    elif pa is not None:
                        obj = pa
                    else:
                        obj = pb
                except Exception:
                    obj = self.pos
            near = self._tmp_near
            if near is not None:
                if obj < 0:
                    q = 0
                elif obj >= len(near):
                    q = len(near) - 1
                else:
                    q = obj
                best = near[q]
            else:
                best = 0
            usados = self._tmp_usados
            if best == 0 or best in usados:
                fis = self._tmp_fis
                bd = None
                for phys, slot in fis:
                    if slot in usados:
                        continue
                    d = abs(phys - obj)
                    if bd is None or d < bd:
                        bd = d
                        best = slot
                if best == 0:
                    raise RuntimeError(
                        'piscina de temporales agotada: %d huecos en uso' %
                        len(usados))
            usados.add(best)
            return -best
        self.n_tmp += 1
        return -self.n_tmp

    def _append_code(self, s):
        if not s:
            return
        self._buf.append(s)
        self._buf_len += len(s)
        if len(self._buf) >= 4096 or self._buf_len >= (1 << 20):
            trozo = ''.join(self._buf)
            self._buf.clear()
            self._buf_len = 0
            if self._stream is not None:
                self._stream.write(trozo)
            else:
                self.code.append(trozo)

    def emit(self, s):
        """Añade órdenes que no mueven el puntero (o que lo mueven sin que importe)."""
        if s and not self.solo:
            buf = self._buf
            buf.append(s)
            n = self._buf_len + len(s)
            self._buf_len = n
            if len(buf) >= 4096 or n >= (1 << 20):
                trozo = ''.join(buf)
                buf.clear()
                self._buf_len = 0
                if self._stream is not None:
                    self._stream.write(trozo)
                else:
                    self.code.append(trozo)

    def _region_idx(self, addr):
        c = self._region_cache
        v = c.get(addr)
        if v is not None:
            return v
        for i, (lo, _fi, _pa, hi) in enumerate(self.regiones):
            if addr >= lo and (hi is None or addr < hi):
                c[addr] = i
                return i
        c[addr] = -1
        return -1

    def _es_region(self, addr):
        return self._region_idx(addr) >= 0

    def _es_arena(self, addr):
        if self.mapa is not None and addr in self.mapa:
            return False
        if self._es_region(addr):
            return False
        for lo, hi in self.mapeables:
            if lo <= addr < hi:
                return False
        return self.arena is not None and addr >= self.arena[0]

    def _es_lineal(self, addr):
        # Región física lineal por debajo de las direcciones lógicas de la
        # arena (p. ej. 12 000..506 679 con ARENA_LOG = 20 000 000).
        if self.mapa is not None and addr in self.mapa:
            return False
        if self._es_region(addr) or self._es_arena(addr):
            return False
        if self.lineal is None or addr < self.lineal:
            return False
        for lo, hi in self.mapeables:
            if lo <= addr < hi:
                return False
        return True

    def _fuera_mapa(self, addr):
        if self.mapa is not None and addr in self.mapa:
            return False
        return (self._es_region(addr) or self._es_arena(addr)
                or self._es_lineal(addr))

    def _fis(self, addr):
        if self.mapa is not None:
            v = self.mapa.get(addr)
            if v is not None:
                return v
        for lo, fi, pa, hi in self.regiones:
            if addr >= lo and (hi is None or addr < hi):
                return fi + pa * (addr - lo)
        if self._es_arena(addr):
            return self.arena[1] + 2 * (addr - self.arena[0])
        if self._es_lineal(addr):
            if self.lineal_fis is not None:
                return self.lineal_fis + (addr - self.lineal)
            return addr
        if self.mapa is not None:
            v = self.mapa.get(addr)
            if v is not None:
                return v
            if (addr >= 0 and self._reserva_pos is not None
                    and self._reserva_usados < self._reserva_pos[1]):
                phys = self._reserva_pos[0] + self._reserva_usados
                self._reserva_usados += 1
                self.mapa[addr] = phys
                self.nuevos_pos.append(addr)
                return phys
            raise FaltaCeldaLayout(addr)
        if self.hueco:
            return addr * 2
        return addr

    def _mover_str(self, p):
        de, self.pos = self.pos, p
        return self._salto(de, p)

    def _salto(self, de, a, evita=()):
        """Órdenes que llevan el puntero de la posición `de` a la `a`."""
        d = a - de
        if (d >= 48 or d <= -48) and self.mapa is not None and not self.solo:
            return salto.salto(de, a, evita)
        return _run('>', d) if d > 0 else _run('<', -d)

    def fila(self, addr, s):
        """`s` desde `addr`; cada > o < pasa a la dirección contigua."""
        if self.solo:
            self.at(addr)
            return
        k = self._fis(addr + 1) - self._fis(addr)
        self.at(addr)
        self.raw(s.replace('>', '>' * k).replace('<', '<' * k))

    def _atf(self, p):
        s = self._mover_str(p)
        if s:
            self._append_code(s)

    def at(self, addr):
        """Mueve el puntero a la celda absoluta `addr`."""
        if not self.solo and self.mapa is not None:
            p = self.mapa.get(addr)
            if p is not None:
                self._atf(p)
                return
        if self.solo:
            if self.prev is not None and self.prev != addr:
                # Clave compacta de 64 bits (dos direcciones con signo de
                # 32 bits) en vez de tupla: ahorra mucha RAM en el grafo de
                # transiciones (millones de entradas en el lector completo).
                p0 = self.prev
                p1 = addr
                assert -(1 << 31) <= p0 < (1 << 31)
                assert -(1 << 31) <= p1 < (1 << 31)
                clave = ((p0 & 0xFFFFFFFF) << 32) | (p1 & 0xFFFFFFFF)
                self.trans[clave] = self.trans.get(clave, 0) + 1
            self.prev = addr
            return
        self._atf(self._fis(addr))

    def raw(self, s):
        """Añade Brainfuck crudo y actualiza la posición del puntero."""
        for ch in s:
            if ch == '>':
                self.pos += 1
            elif ch == '<':
                self.pos -= 1
        if not self.solo:
            self._append_code(s)

    def texto(self):
        if self._buf:
            trozo = ''.join(self._buf)
            self._buf.clear()
            self._buf_len = 0
            if self._stream is not None:
                self._stream.write(trozo)
            else:
                self.code.append(trozo)
        if self._stream is not None:
            return ''
        return ''.join(self.code)


    def set(self, addr, val):
        """addr = val (entero sin signo de 64 bits)."""
        assert 0 <= val <= 0xFFFFFFFFFFFFFFFF, val
        if not self.solo and self.mapa is not None and val <= 20:
            p = self.mapa.get(addr)
            if p is None:
                p = self._fis(addr)
            s = self._mover_str(p) + '[-]'
            if val:
                s += _run('+', val)
            self._append_code(s)
            return
        self.at(addr)
        self.emit('[-]')
        if val <= 20:
            if val:
                self.emit(_run('+', val))
            return
        propio = False
        if self.solo or self.mapa is not None:
            t = self.nuevo_temporal(addr)
            propio = self._tmp_pool != 0
        else:
            t = SCRATCH2 if addr != SCRATCH2 else SCRATCH
        assert t != addr
        try:
            digitos = str(val)
            if not self.solo and val <= 200_000:
                try:
                    d = min(64, abs(self._fis(addr) - self._fis(t)))
                except Exception:
                    d = 0
                coste_dec = 6 * d * max(0, len(digitos) - 1) + 15 * len(digitos)
                if val <= coste_dec:
                    self.emit(_run('+', val))
                    return
            self.emit(_run('+', int(digitos[0])))
            for ch in digitos[1:]:
                d = int(ch)
                self.at(addr)
                self.emit('[')
                self.emit('-')
                self.at(t)
                self.emit('+' * 10)
                self.at(addr)
                self.emit(']')
                self.at(t)
                self.emit('[')
                self.emit('-')
                self.at(addr)
                self.emit('+')
                self.at(t)
                self.emit(']')
                self.at(addr)
                if d:
                    self.emit(_run('+', d))
        finally:
            if propio:
                self._soltar_temporal(t)

    def clear(self, addr):
        if not self.solo and self.mapa is not None:
            p = self.mapa.get(addr)
            if p is None:
                p = self._fis(addr)
            self._append_code(self._mover_str(p) + '[-]')
            return
        self.set(addr, 0)

    def add(self, addr, n):
        if not self.solo and self.mapa is not None:
            if n > 2000 or n < -2000:
                raise AssertionError(n)
            p = self.mapa.get(addr)
            if p is None:
                p = self._fis(addr)
            s = self._mover_str(p)
            if n > 0:
                s += _run('+', n)
            elif n < 0:
                s += _run('-', -n)
            self._append_code(s)
            return
        self.at(addr)
        if n > 0:
            assert n <= 2000, n
            self.emit(_run('+', n))
        elif n < 0:
            assert -n <= 2000, n
            self.emit(_run('-', -n))

    def sub(self, addr, n):
        self.add(addr, -n)

    def copy(self, src, dst, tmp):
        """dst += src, conservando src. El temporal debe valer 0 y ser distinto de src/dst."""
        if not self.solo and self.mapa is not None:
            propio = False
            ps = self.mapa.get(src)
            pd = self.mapa.get(dst)
            rs = -1 if ps is not None else self._region_idx(src)
            rd = -1 if pd is not None else self._region_idx(dst)
            if rs >= 0 or rd >= 0:
                rt = -1 if self.mapa.get(tmp) is not None else self._region_idx(tmp)
                if not (tmp < 0 or (rt >= 0 and (rt == rs or rt == rd))):
                    tmp = self.nuevo_temporal(src, dst)
                    propio = self._tmp_pool != 0
                t = tmp
            elif ((ps is None and self._fuera_mapa(src))
                  or (pd is None and self._fuera_mapa(dst))):
                t = tmp
            else:
                t = self.nuevo_temporal(src, dst)
                propio = self._tmp_pool != 0
            assert src != dst and t != src and t != dst
            try:
                if ps is None:
                    ps = self._fis(src)
                if pd is None:
                    pd = self._fis(dst)
                pt = self.mapa.get(t)
                if pt is None:
                    pt = self._fis(t)
                s = self._mover_str(ps) + '['
                s += self._mover_str(pd) + '+'
                s += self._mover_str(pt) + '+'
                s += self._mover_str(ps) + '-]'
                s += self._mover_str(pt) + '['
                s += self._mover_str(ps) + '+'
                s += self._mover_str(pt) + '-]'
                self._append_code(s)
                return
            finally:
                if propio:
                    self._soltar_temporal(t)
        propio = False
        if self.solo or self.mapa is not None:
            rs = self._region_idx(src)
            rd = self._region_idx(dst)
            if rs >= 0 or rd >= 0:
                rt = self._region_idx(tmp)
                if not (tmp < 0 or (rt >= 0 and (rt == rs or rt == rd))):
                    tmp = self.nuevo_temporal(src, dst)
                    propio = self._tmp_pool != 0
                t = tmp
            elif self._fuera_mapa(src) or self._fuera_mapa(dst):
                t = tmp
            else:
                t = self.nuevo_temporal(src, dst)
                propio = self._tmp_pool != 0
        else:
            t = tmp
        assert src != dst and t != src and t != dst
        try:
            self.at(src)
            self.emit('[')
            self.at(dst)
            self.emit('+')
            self.at(t)
            self.emit('+')
            self.at(src)
            self.emit('-')
            self.emit(']')
            self.at(t)
            self.emit('[')
            self.at(src)
            self.emit('+')
            self.at(t)
            self.emit('-')
            self.emit(']')
        finally:
            if propio:
                self._soltar_temporal(t)

    def move(self, src, dst):
        """dst += src; src = 0. Destructivo."""
        assert src != dst
        self.at(src)
        self.emit('[')
        self.at(dst)
        self.emit('+')
        self.at(src)
        self.emit('-')
        self.emit(']')

    def while_(self, addr, body):
        """while addr != 0: body(). El cuerpo no debe poner addr a 0 (lo hace el bucle)."""
        if self.llamadas is not None:
            marca = self.llamadas.empieza(addr)
            if marca is not None:
                body()
                self.llamadas.acaba(addr, marca, False)
                return
        if not self.solo and self.mapa is not None:
            p = self.mapa.get(addr)
            if p is None:
                p = self._fis(addr)
            self._append_code(self._mover_str(p) + '[')
            body()
            self._append_code(self._mover_str(p) + ']')
            return
        self.at(addr)
        self.emit('[')
        body()
        self.at(addr)
        self.emit(']')

    def abre(self, addr):
        """Un while_ en dos partes: abre(addr) ... cierra(addr, lo que dio)"""
        marca = None
        if self.llamadas is not None:
            marca = self.llamadas.empieza(addr)
        if marca is None:
            self.at(addr)
            self.emit('[')
        return marca

    def cierra(self, addr, marca):
        if marca is None:
            self.at(addr)
            self.emit(']')
        else:
            self.llamadas.acaba(addr, marca, False)

    def if_(self, addr, body):
        """if addr != 0: body(); addr = 0. El cuerpo no debe escribir en addr."""
        if self.llamadas is not None:
            marca = self.llamadas.empieza(addr)
            if marca is not None:
                body()
                self.llamadas.acaba(addr, marca, True)
                return
        if not self.solo and self.mapa is not None:
            p = self.mapa.get(addr)
            if p is None:
                p = self._fis(addr)
            self._append_code(self._mover_str(p) + '[')
            body()
            self._append_code(self._mover_str(p) + '[-]]')
            return
        self.at(addr)
        self.emit('[')
        body()
        self.at(addr)
        self.emit('[-]')
        self.emit(']')

    def not_(self, a, out, tmp, scratch=SCRATCH):
        """out = (a == 0). Conserva a. Limpia `tmp` y `scratch`."""
        assert tmp != out
        self.clear(tmp)
        self.set(out, 1)
        self.copy(a, tmp, scratch)
        self.if_(tmp, lambda: self.clear(out))

    def if_zero(self, cond, body, tmp):
        """if cond == 0: body(). Conserva cond. `tmp` debe valer 0."""
        self.not_(cond, tmp, SCRATCH2)
        self.if_(tmp, body)

    def if_nonzero(self, cond, body, tmp):
        """if cond != 0: body(). Conserva cond. `tmp` debe valer 0."""
        self.set(tmp, 0)
        self.copy(cond, tmp, SCRATCH)
        self.if_(tmp, body)

    def is_zero(self, cond, out, tmp, scratch=SCRATCH):
        """out = 1 si cond == 0; si no 0. Conserva cond, destruye tmp/scratch."""
        self.clear(tmp)
        self.set(out, 1)
        self.copy(cond, tmp, scratch)
        self.if_(tmp, lambda: self.clear(out))

    def is_nonzero(self, cond, out, tmp, scratch=SCRATCH):
        """out = 1 si cond != 0; si no 0. Conserva cond, destruye tmp/scratch."""
        self.clear(tmp)
        self.set(out, 0)
        self.copy(cond, tmp, scratch)
        self.if_(tmp, lambda: self.set(out, 1))

    def if_nonzero_at(self, cond, body, tmp, scratch):
        """Como if_nonzero, pero con celdas de trabajo cercanas al dato."""
        self.set(tmp, 0)
        self.copy(cond, tmp, scratch)
        self.if_(tmp, body)

    def repeat(self, counter, n, body):
        """Repite body() n veces usando `counter` como contador."""
        self.set(counter, n)
        self.while_(counter, lambda: (body(), self.sub(counter, 1)))


    def _usar_intrinsecos(self):
        """True si el BF va a pasar por bf2c.py (layout/mapa/arena/lineal).

        En BF plano (sin layout, p. ej. los intérpretes diminutos de las
        pruebas de emisores) se conserva el cuerpo lento explícito.
        """
        return bool(self.solo or self.mapa is not None
                    or self.arena is not None or self.lineal is not None
                    or self.regiones)

    def _ancla_arit(self, evitar, alternativa=None):
        """Celda temporal a cero para anclar los intrínsecos aritméticos.

        Prefiere SCRATCH2/SCRATCH (siempre a cero entre macros); si ambos
        están ocupados usa `alternativa` o reserva un temporal de layout.
        """
        for c in (SCRATCH2, SCRATCH):
            if c not in evitar:
                return c
        if alternativa is not None and not (self.solo or self.mapa is not None):
            return alternativa
        if self._tmp_pool:
            # El ancla de la aritmética solo es un parámetro simbólico
            # del cuerpo lento (no se emite en BF); basta que sea distinta.
            self.n_tmp += 1
            return -(self._tmp_pool + 1000000 + self.n_tmp)
        return self.nuevo_temporal()

    def sub_cell(self, dst, src, tmp, scratch=None):
        """dst -= src. Conserva src. `tmp` y `scratch` quedan a cero."""
        if scratch is None:
            scratch = SCRATCH
        propio = False
        if scratch >= 0 and (self._region_idx(dst) >= 0
                             or self._region_idx(src) >= 0
                             or self._region_idx(tmp) >= 0):
            rs = self._region_idx(scratch)
            rops = (self._region_idx(dst), self._region_idx(src),
                    self._region_idx(tmp))
            if rs < 0 or rs not in rops:
                scratch = self.nuevo_temporal(dst, src)
                propio = self._tmp_pool != 0
        try:
            if self._usar_intrinsecos():
                assert tmp != dst and tmp != src and tmp != scratch, (dst, src, tmp, scratch)
                assert scratch != dst and scratch != src, (dst, src, tmp, scratch)
                if self.solo:
                    for x in (dst, src, tmp, scratch):
                        self.at(x)
                self.set(tmp, 0)
                self.clear(scratch)
                anchor = self._ancla_arit({dst, src, tmp, scratch}, tmp)
                if self.solo or self.mapa is not None:
                    t2 = self._ancla_arit({dst, src, tmp, scratch, anchor})
                else:
                    t2 = tmp
                import indice
                indice.resta_rapida(self, anchor, dst, dst, src, tmp,
                                    scratch, t2)
                return
            self.set(tmp, 0)
            self.clear(scratch)
            self.copy(src, tmp, scratch)
            self.while_(tmp, lambda: (self.sub(dst, 1), self.sub(tmp, 1)))
        finally:
            if propio:
                self._soltar_temporal(scratch)

    def _lt_bf(self, a, b, out, t, u, tmp, scratch=SCRATCH):
        """Caída lenta en BF puro de `lt` (cuerpo equivalente del intrínseco)."""
        if scratch >= 0:
            rops = {self._region_idx(x) for x in (a, b, out, t, u, tmp)}
            rops.discard(-1)
            if rops and self._region_idx(scratch) not in rops:
                scratch = self.nuevo_temporal()
        assert len({t, u, tmp, scratch}) == 4 and not ({t, u, tmp, scratch} & {a, b}), (a, b, out, t, u, tmp, scratch)
        self.clear(t)
        self.clear(u)
        self.clear(tmp)
        self.clear(scratch)
        self.copy(a, t, scratch)
        self.copy(b, u, scratch)

        def vuelta():
            self.sub(t, 1)
            self.move(u, tmp)
            self.at(scratch)
            self.emit('+')

            def positivo():
                self.sub(tmp, 1)
                self.clear(scratch)
                self.move(tmp, u)

            self.if_(tmp, positivo)
            self.if_(scratch, lambda: self.clear(t))

        self.while_(t, vuelta)
        self.clear(out)
        self.move(u, tmp)
        self.if_(tmp, lambda: self.set(out, 1))

    def lt(self, a, b, out, t, u, tmp, scratch=SCRATCH):
        """out = 1 si a < b, si no 0. Conserva a y b; deja temporales a 0.

        Usa el intrínseco `indice.menor_rapida` (O(1) en bf2c); el cuerpo BF
        lento equivalente vive en `_lt_bf`.
        """
        if not self._usar_intrinsecos():
            return self._lt_bf(a, b, out, t, u, tmp, scratch=scratch)
        assert len({t, u, tmp, scratch}) == 4 and not ({t, u, tmp, scratch} & {a, b}), (a, b, out, t, u, tmp, scratch)
        if self.solo:
            for x in (a, b, out, t, u, tmp, scratch):
                self.at(x)
        self.clear(t)
        self.clear(u)
        self.clear(tmp)
        self.clear(scratch)
        alternativa = next(x for x in (t, u, tmp, scratch) if x != out)
        anchor = self._ancla_arit({a, b, out, t, u, tmp, scratch},
                                  alternativa)
        import indice
        indice.menor_rapida(self, anchor, a, b, out, t, u, tmp, scratch)

    def eq_char(self, c, k, out, tmp, tmp2):
        """out = 1 si el byte c == k, si no 0. Conserva c."""
        propio = False
        if tmp == c or tmp == out:
            tmp = self.nuevo_temporal(c, out)
            propio = self._tmp_pool != 0
        else:
            rc = self._region_idx(c)
            ro = self._region_idx(out)
            if (rc >= 0 or ro >= 0) and tmp >= 0 and self._region_idx(tmp) not in (rc, ro):
                tmp = self.nuevo_temporal(c, out)
                propio = self._tmp_pool != 0
        try:
            import indice
            if indice.igual_k(self, c, k, out, tmp):
                return
            self.clear(tmp)
            self.set(out, 0)
            self.copy(c, out, tmp)
            self.sub(out, k)
            self.set(tmp, 1)
            self.if_(out, lambda: self.clear(tmp))
            self.move(tmp, out)
        finally:
            if propio:
                self._soltar_temporal(tmp)

    def and_(self, a, b, out, tmp):
        """out = a && b (a y b son 0/1). Conserva a y b; limpia tmp."""
        self.set(out, 0)
        self.clear(tmp)
        self.copy(b, tmp, out)
        def cuerpo():
            self.clear(tmp)
            self.copy(a, out, tmp)
        self.if_(tmp, cuerpo)

    def or_(self, a, b, out, tmp):
        """out = a || b (a y b son 0/1). Conserva a y b; limpia tmp."""
        self.set(out, 0)
        self.clear(tmp)
        self.copy(a, out, tmp)
        self.copy(b, out, tmp)
        self.clear(tmp)
        def marca():
            self.set(tmp, 1)
        self.if_(out, marca)
        self.move(tmp, out)


    def read_into(self, addr):
        """Lee un byte de stdin. El runtime pone 0 al llegar a EOF."""
        self.at(addr)
        self.emit(',')

    def out_cell(self, addr):
        self.at(addr)
        self.emit('.')

    def out_const(self, val):
        self.set(SCRATCH, val)
        self.out_cell(SCRATCH)
        self.clear(SCRATCH)

    def out_str(self, s):
        for ch in s:
            self.out_const(ord(ch))




def _desempaquetar_trans(trans):
    """Itera (u, v, w) de b.trans; acepta claves empaquetadas o tuplas."""
    for k, w in trans.items():
        if isinstance(k, tuple):
            yield k[0], k[1], w
        else:
            u = k >> 32
            if u & 0x80000000:
                u -= 1 << 32
            v = k & 0xFFFFFFFF
            if v & 0x80000000:
                v -= 1 << 32
            yield u, v, w

def optimizar_layout(trans, pasadas_espectrales=280, pasadas_locales=80):
    """Calcula un mapa logico->fisico que minimiza los bytes de > y <."""
    adj = {}
    for (u, v), w in trans.items():
        if u == v:
            continue
        if u not in adj:
            adj[u] = {}
        if v not in adj:
            adj[v] = {}
        adj[u][v] = adj[u].get(v, 0) + w
        adj[v][u] = adj[v].get(u, 0) + w
    nodos = sorted(adj)
    n = len(nodos)
    if n == 0:
        return {}
    idx = {u: i for i, u in enumerate(nodos)}
    listas = []
    grados = []
    for u in nodos:
        fila = [(idx[v], w) for v, w in adj[u].items()]
        listas.append(fila)
        grados.append(sum(w for _, w in fila))
    x = [((i * 2654435761) % 65521) / 65521.0 - 0.5 for i in range(n)]
    for _ in range(pasadas_espectrales):
        y = [0.0] * n
        for i in range(n):
            g = grados[i]
            if g:
                s = 0.0
                for j, w in listas[i]:
                    s += w * x[j]
                y[i] = s / g
        media = sum(y) / n
        norm = 0.0
        for i in range(n):
            v = y[i] - media
            y[i] = v
            norm += v * v
        if norm < 1e-18:
            break
        inv = 1.0 / (norm ** 0.5)
        x = [v * inv for v in y]
    orden = sorted(range(n), key=lambda i: x[i])
    pos = [0] * n
    for p, i in enumerate(orden):
        pos[i] = p
    for _ in range(pasadas_locales):
        cambios = 0
        for rango in (range(n - 1), range(n - 2, -1, -1)):
            for p in rango:
                a = orden[p]
                b = orden[p + 1]
                delta = 0
                for v, w in listas[a]:
                    if v != b:
                        delta += w if pos[v] < p else -w
                for v, w in listas[b]:
                    if v != a:
                        delta += -w if pos[v] < p else w
                if delta < 0:
                    orden[p] = b
                    orden[p + 1] = a
                    pos[a] = p + 1
                    pos[b] = p
                    cambios += 1
        if not cambios:
            break
    return {u: pos[i] for i, u in enumerate(nodos)}


def resolver_layout(b, k_scratch=64, mapeables=None):
    """Coloca datos y reparte los temporales autónomos entre celdas de scratch.

    Versión compacta: decodifica `b.trans` una vez a listas de aristas, solo
    guarda las adyacencias temporal-dato que hacen falta y elige la celda de
    scratch de cada temporal por mediana ponderada (convexidad de
    sum w*|pr-pv|) en vez de probar las 64 celdas una a una.  El resultado es
    un layout válido (y de coste igual o menor) en mucho menos tiempo y RAM.
    """
    from bisect import bisect_left
    trans = b.trans
    if not trans:
        return {}
    arena_log = b.arena[0] if b.arena is not None else None
    lineal = getattr(b, 'lineal', None)
    regiones = tuple(getattr(b, 'regiones', ()) or ())

    def en_arena(u):
        if u < 0:
            return False
        for lo, _fi, _pa, hi in regiones:
            if u >= lo and (hi is None or u < hi):
                return True
        if mapeables:
            for lo, hi in mapeables:
                if lo <= u < hi:
                    return False
        if arena_log is not None and u >= arena_log:
            return True
        if lineal is not None and u >= lineal:
            return True
        return False

    from array import array
    datos_set = set()
    temps_set = set()
    eu = array('i')
    ev = array('i')
    ew = array('Q')
    temp_data = {}
    for u, v, w in _desempaquetar_trans(trans):
        if u < 0:
            temps_set.add(u)
        elif not en_arena(u):
            datos_set.add(u)
        if v < 0:
            temps_set.add(v)
        elif not en_arena(v):
            datos_set.add(v)
        if u == v or en_arena(u) or en_arena(v):
            continue
        eu.append(u)
        ev.append(v)
        ew.append(w)
        if u < 0 and v >= 0:
            fila = temp_data.get(u)
            if fila is None:
                fila = {}
                temp_data[u] = fila
            fila[v] = fila.get(v, 0) + w
        elif v < 0 and u >= 0:
            fila = temp_data.get(v)
            if fila is None:
                fila = {}
                temp_data[v] = fila
            fila[u] = fila.get(u, 0) + w
    if mapeables:
        for _lo, _hi in mapeables:
            for _u in range(_lo, _hi):
                if _u not in datos_set and not en_arena(_u):
                    datos_set.add(_u)
    tiempos = None
    temps = sorted(temps_set)
    datos = sorted(datos_set)
    if not datos:
        todos = sorted(temps_set | datos_set)
        return {u: i for i, u in enumerate(todos)}

    # Mejor vecino dato de cada temporal (mismo desempate que max((w, v))).
    mejor_vecino = {}
    for t, fila in temp_data.items():
        mejor_vecino[t] = max((w, v) for v, w in fila.items())[1]

    contraido = {}
    cget = contraido.get
    for i in range(len(eu)):
        u = eu[i]
        v = ev[i]
        w = ew[i]
        if u < 0:
            a = mejor_vecino.get(u)
            if a is None:
                continue
        else:
            a = u
        if v < 0:
            bb = mejor_vecino.get(v)
            if bb is None:
                continue
        else:
            bb = v
        if a != bb:
            clave = (a, bb)
            contraido[clave] = cget(clave, 0) + w

    def completar(m):
        ocupadas = set(m.values())
        siguiente = (max(ocupadas) + 1) if ocupadas else 0
        for u in datos:
            if u not in m:
                while siguiente in ocupadas:
                    siguiente += 1
                m[u] = siguiente
                ocupadas.add(siguiente)
                siguiente += 1
        return m

    def asignar(usados, m, final=False):
        """Reparte cada temporal en la celda de scratch de coste mínimo."""
        if final:
            cands = sorted((m[r], r) for r in usados)
        else:
            cands = sorted((m.get(r, 0), r) for r in usados)
        pos_c = [p for p, _ in cands]
        res = {}
        primero = usados[0]
        mget = m.get
        for t in temps:
            fila = temp_data.get(t)
            if not fila:
                res[t] = primero
                continue
            pares = []
            total = 0
            for v, w in fila.items():
                pos = mget(v)
                if pos is None:
                    continue
                pares.append((pos, w))
                total += w
            if not pares:
                res[t] = primero
                continue
            if len(pares) > 1:
                pares.sort()
            acc = 0
            lo = pares[0][0]
            for pv, w in pares:
                acc += w
                if 2 * acc >= total:
                    lo = pv
                    break
            idx = bisect_left(pos_c, lo)
            best_r = None
            best_c = None
            for j in (idx - 1, idx):
                if 0 <= j < len(cands):
                    pr, r = cands[j]
                    c = 0
                    for pv, w in pares:
                        d = pr - pv
                        c += w * (d if d >= 0 else -d)
                    if best_c is None or c < best_c:
                        best_c = c
                        best_r = r
            if best_r is None:
                best_r = primero
            res[t] = best_r
        return res

    m = completar(optimizar_layout(contraido, pasadas_espectrales=60, pasadas_locales=60))
    del contraido
    if k_scratch > len(datos):
        k_scratch = len(datos)
    ids = [-1000000 - i for i in range(k_scratch)]
    orden_datos = sorted(datos, key=lambda u: m.get(u, 0))
    for i, r in enumerate(ids):
        m[r] = orden_datos[min(len(orden_datos) - 1, (i * len(orden_datos)) // k_scratch)]
    usados = list(ids)
    asignacion = {}
    for ronda in range(2):
        nuevos = asignar(usados, m)
        asignacion = nuevos
        reemplazo = nuevos
        fusionado = {}
        fget = fusionado.get
        rget = reemplazo.get
        for i in range(len(eu)):
            a = rget(eu[i], eu[i])
            bb = rget(ev[i], ev[i])
            if a != bb:
                clave = (a, bb)
                fusionado[clave] = fget(clave, 0) + ew[i]
        m = completar(optimizar_layout(
            fusionado,
            pasadas_espectrales=60, pasadas_locales=60))
        presentes = set()
        for u, v in fusionado:
            presentes.add(u)
            presentes.add(v)
        usados = [r for r in usados if r in presentes]
        if not usados and ids:
            r = ids[0]
            m[r] = max(m.values(), default=-1) + 1
            usados = [r]
    asignacion = asignar(usados, m, final=True)
    mapa = {}
    for u in datos:
        mapa[u] = m[u]
    for t in temps:
        r = asignacion[t]
        mapa[t] = m[r]
    assert len(set(mapa[u] for u in datos)) == len(datos)
    posiciones_scratch = [m[r] for r in usados]
    assert len(set(posiciones_scratch)) == len(posiciones_scratch)
    assert not (set(posiciones_scratch) & set(mapa[u] for u in datos))
    return mapa

if __name__ == '__main__':
    b = BF()
    b.out_str('Hola\n')
    print(b.texto())
