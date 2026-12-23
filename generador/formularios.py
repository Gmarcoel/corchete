"""Form XObjects, patrones de teselado y caches en Brainfuck puro.

El modulo reune las piezas para Form XObjects repetidos, patrones de
mosaico anidados y caches persistentes en la cinta:

  - `CacheFormas`: cache de slots fijos sobre la cinta con claves de 6 bytes
    (identificador de objeto/patron, matriz/tamano proyectado cuantizado),
    busqueda lineal, asignacion con desalojo FIFO o LRU acotada, y carga util
    generica de `cap` celdas por slot.  Incluye almacenamiento/recuperacion de
    un bitmap RGB (3 celdas por pixel, `3*ancho*alto` celdas) y de una lista
    de formas (registros de `stride` celdas, p. ej. rectangulos de 7 campos).
  - Motor Python de patrones de teselado `PatronTeselado`: matriz afines
    arbitrarias (rotacion, escala, traslacion), celdas `BBox`/`XStep`/`YStep`,
    recursion de patrones anidados, corte por tamano proyectado con color
    medio recursivo calculado por areas, y descenso con culling para
    matrices enormes con exponente compartido.
  - Prototipo BF `BaldosaBF` / `emitir_pintar_baldosa`: motor de mosaico
    axis-aligned con cache de baldosa (slot + bitmap RGB), patrones anidados
    hasta `max_prof` niveles, corte por color medio precalculado cuando la
    celda hija cae por debajo de `umbral` px y volcado por pixeles a un
    framebuffer `color_alfa.Marco`.
  - Integracion de Form XObjects: clave `(objeto, matriz, tamano proyectado)`
    cuantizada, guardado de la lista de formas ya transformada a dispositivo y
    reutilizacion entre paginas dentro de un mismo proceso.

Todo el BF que se emite son las ocho ordenes estandar con celdas sin signo de
64 bits, generado con `bfasm.BF`.  Las matrices indexadas usan el dialecto de
corredor izquierdo de `indice.py` (elemento i en base_alta - i) y reservan la
zona publica del corredor a la izquierda, de modo que el programa tambien es
correcto en un interprete generico y no solo con la bajada O(1) de `bf2c.py`.
"""

from contextlib import contextmanager

import color_alfa as ca
import cobertura as co
import indice
from bfasm import BF
from cache_persistente import (empaquetar_clave48, desempaquetar_clave48,
                               empaquetar_clave_campos)

CLAVE_N = 6


def empaquetar_clave(clave):
    """Clave de 6 bytes -> entero de 48 bits (compresión de claves).

    La caché BF ``CacheFormas`` conserva los 6 bytes en 6 celdas para que la
    comparación sea por bytes acotados; esta representación compacta se usa
    en ``CacheFormasPython``, en preparse y en pruebas/volcados.
    """
    return empaquetar_clave48(clave)


def desempaquetar_clave(valor):
    """Entero de 48 bits -> tupla de 6 bytes (inversa de ``empaquetar_clave``)."""
    return desempaquetar_clave48(valor)


def clave_campos_comprimida(valores, anchos):
    """Atajo a ``cache_persistente.empaquetar_clave_campos``."""
    return empaquetar_clave_campos(valores, anchos)


def _poner(b, addr, val):
    b.set(int(addr), int(val))


def _copia(b, dst, src, tmp):
    b.clear(dst)
    b.copy(src, dst, tmp)


def _suma_a(b, dst, src, tmp):
    b.copy(src, dst, tmp)


def _resta_var(b, dst, src, t1, t2):
    b.clear(t1)
    b.copy(src, t1, t2)
    b.while_(t1, lambda: (b.sub(dst, 1), b.sub(t1, 1)))
    b.clear(t2)


def _eq_byte(b, a, c, out, t1, t2, fl, aux):
    b.set(out, 1)
    b.clear(t1)
    b.copy(a, t1, aux)
    b.clear(t2)
    b.copy(c, t2, aux)

    def si_cero():
        b.clear(out)
        b.clear(t1)

    def si_no_cero():
        b.sub(t2, 1)
        b.sub(t1, 1)

    def vuelta():
        b.if_zero(t2, si_cero, fl)
        b.if_nonzero(t2, si_no_cero, fl)

    b.while_(t1, vuelta)
    b.if_nonzero(t2, lambda: b.clear(out), fl)
    b.clear(t1)
    b.clear(t2)
    b.clear(fl)


def _lt_var(b, a, c, out, t1, t2, u, fl, aux):
    b.lt(a, c, out, t1, t2, fl, aux)
    b.clear(t1)
    b.clear(t2)
    b.clear(fl)
    b.clear(aux)


def _mul_var(b, dst, a_cell, c_cell, cnt, tmp):
    b.clear(dst)
    b.clear(cnt)
    b.copy(a_cell, cnt, tmp)
    b.while_(cnt, lambda: (_suma_a(b, dst, c_cell, tmp), b.sub(cnt, 1)))
    b.clear(tmp)


class CacheFormas:
    """Cache de Form XObjects/recursos en cinta con slots fijos y desalojo.

    Parametros:
      - `n_slots`: numero de entradas (1..64).
      - `cap`: celdas de carga util por slot (el bitmap RGB de w*h pixeles
        ocupa `3*w*h`; una lista de n formas de `stride` campos ocupa
        `n*stride`).  Debe haber al menos un slot libre de mas que la
        profundidad de anidamiento si se construyen baldosas hijas dentro de
        la construccion de la padre.
      - `politica`: 'lru' (recencia acotada 0..n_slots-1) o 'fifo' (orden de
        insercion).
      - `base`: primera celda del estado (>= 100; 0 y 1 son SCRATCH de bfasm).

    Memoria en celdas de 64 bits (8 bytes en la cinta de bf2c.py):
      escalares fijos (~18 + 64 temporales) + zona publica del corredor
      (`max_idx + 2`) + metadatos (`(CLAVE_N + 6)*n_slots`: clave, valida,
      uso, tipo, ancho, alto, largo) + carga util `n_slots*cap`.
    Coste: `emitir_buscar` compara hasta `n_slots` claves de 6 bytes (cada
    byte <= 255, comparacion por pares O(255)); `emitir_asignar` recorre los
    slots dos veces y ordena la recencia con comparaciones pequenas; copiar
    un bitmap cuesta O(celdas) accesos indexados (O(1) con bf2c.py).
    """

    def __init__(self, n_slots=4, cap=32, politica='lru', base=100,
                 limite=(1 << 24)):
        assert 1 <= n_slots <= 64
        assert cap >= 1
        assert politica in ('lru', 'fifo')
        assert base >= 100
        # `limite` es la capacidad total de la cinta en celdas (por defecto la
        # cinta de 16 MiB celdas de bf2c.py).  La región lineal del lector
        # (base >= LINEAL_LOG = 9.000.000) necesita este límite ampliado.
        self.limite = int(limite)
        self.n_slots = n_slots
        self.cap = cap
        self.politica = politica
        self.lru = politica == 'lru'
        self.base = base
        self.n_trabajo = 128
        self.n_g = 128
        nombres = ['N_SLOTS', 'CAP', 'MAX_USO', 'LRU', 'ACIERTOS', 'FALLOS',
                   'SLOT', 'HIT', 'IDX_TMP']
        nombres += ['CLAVE_%d' % i for i in range(CLAVE_N)]
        nombres += ['T%d' % i for i in range(self.n_trabajo)]
        self.g0 = base + len(nombres)
        nombres += ['G%d' % i for i in range(self.n_g)]
        self._off = {n: i for i, n in enumerate(nombres)}
        self._sp = 0
        max_idx = max(n_slots * cap - 1, n_slots - 1)
        self.max_idx = max_idx
        escalares_fin = base + len(nombres) - 1
        self.corredor = escalares_fin + max_idx + 3
        d = self.corredor + 3
        self.base_arr = {}
        self.tam_arr = {}
        self._arrs = {}

        def arr(nombre, tam):
            nonlocal d
            self.tam_arr[nombre] = tam
            self.base_arr[nombre] = d + tam - 1
            self._arrs[nombre] = (d, d + tam - 1)
            d += tam

        for j in range(CLAVE_N):
            arr('clave%d' % j, n_slots)
        for nombre in ('valida', 'uso', 'tipo', 'ancho', 'alto', 'largo'):
            arr(nombre, n_slots)
        arr('payload', n_slots * cap)
        self.fin_cinta = d
        assert self.fin_cinta < self.limite, (self.fin_cinta, self.limite)

    def c(self, nombre):
        """Direccion absoluta de una celda escalar nombrada."""
        return self.base + self._off[nombre]

    def g(self, i):
        """Celda de trabajo del motor de patrones (indice 0..47)."""
        return self.g0 + i

    def _dir_arr(self, nombre, i):
        return self.base_arr[nombre] - i

    @contextmanager
    def reserva(self, b, n):
        """Reserva celdas T del pool y emite su limpieza al salir."""
        inicio = self._sp
        assert inicio + n <= self.n_trabajo, 'desbordamiento de trabajo'
        celdas = [self.c('T%d' % (inicio + i)) for i in range(n)]
        self._sp = inicio + n
        try:
            yield celdas
        finally:
            for celda in celdas:
                b.clear(celda)
            self._sp = inicio

    def iniciar(self, b, limpiar_corredor=True):
        """Fija constantes, limpia cabeceras, metadatos y la zona publica.

        Con `limpiar_corredor=False` no recorre la zona publica del corredor
        (hasta `n_slots*cap` celdas): en una cinta nueva ya vale cero y ahorra
        emitir un `[-]` por cada indice.  Los metadatos se limpian igualmente,
        asi que un cache reutilizado entre paginas solo invalida sus slots sin
        tocar la carga util.
        """
        _poner(b, self.c('N_SLOTS'), self.n_slots)
        _poner(b, self.c('CAP'), self.cap)
        _poner(b, self.c('MAX_USO'), max(0, self.n_slots - 1))
        _poner(b, self.c('LRU'), 1 if self.lru else 0)
        for nombre in ('ACIERTOS', 'FALLOS', 'SLOT', 'HIT', 'IDX_TMP'):
            b.clear(self.c(nombre))
        for j in range(CLAVE_N):
            b.clear(self.c('CLAVE_%d' % j))
        for i in range(self.n_trabajo):
            b.clear(self.c('T%d' % i))
        for nombre, tam in self.tam_arr.items():
            if nombre == 'payload':
                continue
            for i in range(tam):
                b.clear(self._dir_arr(nombre, i))
        if limpiar_corredor:
            lo = self.corredor - self.max_idx - 2
            hi = self.corredor + 2
            for addr in range(lo, hi + 1):
                b.at(addr)
                b.emit('[-]')

    def cargar_clave(self, b, bytes4):
        """Escribe la clave de 6 bytes (0..255) en las celdas CLAVE_j."""
        assert len(bytes4) == CLAVE_N
        for j, v in enumerate(bytes4):
            assert 0 <= int(v) <= 255
            _poner(b, self.c('CLAVE_%d' % j), int(v))

    def _leer(self, b, nombre, idx, out):
        indice.leer_idx(b, corredor=self.corredor, base=self.base_arr[nombre],
                        idx=idx, out=out, tmp=self.c('IDX_TMP'))

    def _escribir(self, b, nombre, idx, val):
        indice.escribir_idx(b, corredor=self.corredor,
                            base=self.base_arr[nombre], idx=idx, val=val,
                            tmp=self.c('IDX_TMP'))

    def leer_meta(self, b, nombre, idx, out):
        """out = metadato `nombre` del slot `idx` (conserva idx)."""
        self._leer(b, nombre, idx, out)

    def escribir_meta(self, b, nombre, idx, val):
        """metadato `nombre` del slot `idx` = val (conserva idx y val)."""
        self._escribir(b, nombre, idx, val)

    def leer_payload(self, b, slot, i, out):
        """out = payload[slot][i] (conserva slot e i)."""
        with self.reserva(b, 6) as w:
            flat, a, c1, c2, c3, c4 = w
            self._offset_slot(b, slot, flat, a, c1)
            _suma_a(b, flat, i, a)
            self._leer(b, 'payload', flat, out)

    def escribir_payload(self, b, slot, i, val):
        """payload[slot][i] = val (conserva slot, i y val)."""
        with self.reserva(b, 6) as w:
            flat, a, c1, c2, c3, c4 = w
            self._offset_slot(b, slot, flat, a, c1)
            _suma_a(b, flat, i, a)
            self._escribir(b, 'payload', flat, val)

    def _offset_slot(self, b, slot, out, a, tmp):
        b.clear(a)
        b.clear(tmp)
        b.copy(slot, a, tmp)
        b.clear(out)
        b.while_(a, lambda: (b.add(out, self.cap), b.sub(a, 1)))
        b.clear(a)
        b.clear(tmp)

    def _claves_iguales(self, b, idx, out):
        with self.reserva(b, 12) as w:
            v, eq, t1, t2, fl, aux = w[:6]
            b.set(out, 1)
            for j in range(CLAVE_N):
                self._leer(b, 'clave%d' % j, idx, v)
                _eq_byte(b, v, self.c('CLAVE_%d' % j), eq, t1, t2, fl, aux)
                b.if_zero(eq, lambda: b.clear(out), fl)

    def _marcar_reciente(self, b, slot_ref):
        with self.reserva(b, 14) as w:
            s, cnt, v, u, fl, aux, t1, t2, u1, u2 = w[:10]
            b.clear(s)
            b.set(cnt, self.n_slots)
            maxc = self.c('MAX_USO')

            def cuerpo():
                self._leer(b, 'valida', s, v)
                def si_valido():
                    with self.reserva(b, 8) as z:
                        eq, f2 = z[0], z[1]
                        _eq_byte(b, s, slot_ref, eq, z[2], z[3], z[4], z[5])
                        def igual():
                            _poner(b, u, 0)
                            self._escribir(b, 'uso', s, u)
                        def distinto():
                            self._leer(b, 'uso', s, u)
                            _lt_var(b, u, maxc, fl, t1, t2, z[6], z[7], aux)
                            def menor():
                                b.add(u, 1)
                                self._escribir(b, 'uso', s, u)
                            b.if_nonzero(fl, menor, z[6])
                        b.if_nonzero(eq, igual, z[6])
                        b.if_zero(eq, distinto, z[6])
                b.if_nonzero(v, si_valido, fl)
                b.add(s, 1)
                b.sub(cnt, 1)

            b.while_(cnt, cuerpo)

    def _tocar(self, b):
        if not self.lru:
            return
        with self.reserva(b, 4) as w:
            slot, aux, fl, t = w
            _copia(b, slot, self.c('SLOT'), aux)
            self._marcar_reciente(b, slot)

    def emitir_buscar(self, b):
        """Busca la clave actual: deja HIT=1/0 y SLOT con el indice si acierta."""
        with self.reserva(b, 14) as w:
            idx, cnt, val, fl, aux, t1, t2, eq = w[:8]
            b.clear(self.c('HIT'))
            b.clear(self.c('SLOT'))
            b.clear(idx)
            b.set(cnt, self.n_slots)

            def cuerpo():
                self._leer(b, 'valida', idx, val)
                def si_valida():
                    with self.reserva(b, 12) as z:
                        h = z[0]
                        _copia(b, h, self.c('HIT'), z[1])
                        def cuando_miss():
                            with self.reserva(b, 6) as y:
                                _copia(b, y[0], idx, y[1])
                                self._claves_iguales(b, y[0], eq)
                                def si_igual():
                                    _poner(b, self.c('HIT'), 1)
                                    with self.reserva(b, 4) as q:
                                        _copia(b, self.c('SLOT'), y[0], q[0])
                                    self._tocar(b)
                                b.if_nonzero(eq, si_igual, y[2])
                        b.if_zero(h, cuando_miss, z[2])
                b.if_nonzero(val, si_valida, fl)
                b.add(idx, 1)
                b.sub(cnt, 1)

            b.while_(cnt, cuerpo)
            b.clear(val)
            b.clear(t1)
            b.clear(t2)
            with self.reserva(b, 4) as q:
                h = q[0]
                _copia(b, h, self.c('HIT'), q[1])
                def al_hit():
                    b.add(self.c('ACIERTOS'), 1)
                b.if_nonzero(h, al_hit, q[2])

    def emitir_asignar(self, b):
        """Elige slot libre o victima (max edad), guarda la clave y lo marca."""
        with self.reserva(b, 22) as w:
            idx, cnt, val, libre, elegido, best, u, best_u, fl, aux, t1, t2, u1, u2, hay_best = w[:15]
            b.clear(libre)
            b.clear(elegido)
            b.clear(idx)
            b.set(cnt, self.n_slots)

            def buscar_libre():
                self._leer(b, 'valida', idx, val)
                def procesar():
                    with self.reserva(b, 8) as z:
                        h = z[0]
                        _copia(b, h, libre, z[1])
                        def cuando_no_hay():
                            with self.reserva(b, 5) as q:
                                _copia(b, elegido, idx, q[0])
                                _poner(b, libre, 1)
                        b.if_zero(h, cuando_no_hay, z[2])
                b.if_zero(val, procesar, fl)
                b.add(idx, 1)
                b.sub(cnt, 1)

            b.while_(cnt, buscar_libre)
            b.clear(hay_best)
            b.clear(best_u)
            b.clear(idx)
            b.set(cnt, self.n_slots)

            def buscar_victima():
                self._leer(b, 'valida', idx, val)
                def si_valida():
                    with self.reserva(b, 16) as z:
                        h, hb, uu, f = z[0], z[1], z[2], z[3]
                        self._leer(b, 'uso', idx, uu)
                        _copia(b, h, hay_best, z[4])
                        def sin_best():
                            with self.reserva(b, 5) as q:
                                _copia(b, best_u, uu, q[0])
                                _copia(b, elegido, idx, q[0])
                                _poner(b, hay_best, 1)
                        b.if_zero(h, sin_best, z[5])
                        _lt_var(b, best_u, uu, fl, z[6], z[7], z[8], z[9], z[10])
                        def con_best():
                            with self.reserva(b, 5) as q:
                                _copia(b, best_u, uu, q[0])
                                _copia(b, elegido, idx, q[0])
                        b.if_nonzero(fl, con_best, z[11])
                b.if_nonzero(val, si_valida, fl)
                b.add(idx, 1)
                b.sub(cnt, 1)

            b.clear(val)
            b.clear(t1)
            b.clear(t2)
            with self.reserva(b, 4) as z:
                h = z[0]
                _copia(b, h, libre, z[1])
                def sin_libre():
                    with self.reserva(b, 4) as q:
                        b.clear(idx)
                        b.set(cnt, self.n_slots)
                        b.while_(cnt, buscar_victima)
                b.if_zero(h, sin_libre, z[2])
            _copia(b, self.c('SLOT'), elegido, aux)
            for j in range(CLAVE_N):
                self._escribir(b, 'clave%d' % j, elegido, self.c('CLAVE_%d' % j))
            _poner(b, val, 1)
            self._escribir(b, 'valida', elegido, val)
            _poner(b, val, 0)
            self._escribir(b, 'uso', elegido, val)
            self._escribir(b, 'tipo', elegido, val)
            self._escribir(b, 'ancho', elegido, val)
            self._escribir(b, 'alto', elegido, val)
            self._escribir(b, 'largo', elegido, val)
            b.add(self.c('FALLOS'), 1)
            with self.reserva(b, 4) as q:
                sl = q[0]
                _copia(b, sl, self.c('SLOT'), q[1])
                self._marcar_reciente(b, sl)

    def _fijar_meta_lista(self, b, slot, tipo, ancho, alto, largo):
        with self.reserva(b, 4) as w:
            v = w[0]
            _poner(b, v, tipo)
            self._escribir(b, 'tipo', slot, v)
            self._escribir(b, 'ancho', slot, ancho)
            self._escribir(b, 'alto', slot, alto)
            self._escribir(b, 'largo', slot, largo)

    def emitir_guardar_bitmap(self, b, slot, ancho, alto, src_base):
        """Copia un bitmap RGB de `src_base` (bitmap[0]) al slot y fija meta.

        `src_base` es la celda del elemento 0 del array reversible (elemento i
        en src_base - i); `ancho` y `alto` son celdas con las dimensiones.
        """
        with self.reserva(b, 18) as w:
            prod, largo, i, cnt, flat, v, base_slot, aux, t1, t2, u, out = w[:12]
            _mul_var(b, prod, ancho, alto, cnt, t1)
            _copia(b, largo, prod, t1)
            _suma_a(b, largo, prod, t1)
            _suma_a(b, largo, prod, t1)
            self._offset_slot(b, slot, base_slot, aux, t1)
            b.clear(i)
            b.clear(cnt)
            b.copy(largo, cnt, aux)
            def copia():
                indice.leer_idx(b, corredor=self.corredor, base=int(src_base),
                                idx=i, out=v, tmp=self.c('IDX_TMP'))
                _copia(b, flat, base_slot, aux)
                _suma_a(b, flat, i, aux)
                self._escribir(b, 'payload', flat, v)
                b.add(i, 1)
                b.sub(cnt, 1)
            b.while_(cnt, copia)
            _poner(b, v, 1)
            self._escribir(b, 'tipo', slot, v)
            self._escribir(b, 'ancho', slot, ancho)
            self._escribir(b, 'alto', slot, alto)
            self._escribir(b, 'largo', slot, largo)

    def emitir_guardar_lista(self, b, slot, num, stride, src_base):
        """Copia una lista de `num*stride` celdas al slot (tipo 2)."""
        with self.reserva(b, 16) as w:
            largo, t1, t2, i, cnt, flat, v, out, base_slot, aux = w[:10]
            _mul_var(b, largo, num, stride, cnt, aux)
            self._offset_slot(b, slot, base_slot, aux, t1)
            b.clear(i)
            b.clear(cnt)
            b.copy(largo, cnt, aux)
            def copia():
                indice.leer_idx(b, corredor=self.corredor, base=int(src_base),
                                idx=i, out=v, tmp=self.c('IDX_TMP'))
                _copia(b, flat, base_slot, aux)
                _suma_a(b, flat, i, aux)
                self._escribir(b, 'payload', flat, v)
                b.add(i, 1)
                b.sub(cnt, 1)
            b.while_(cnt, copia)
            _poner(b, v, 2)
            self._escribir(b, 'tipo', slot, v)
            self._escribir(b, 'ancho', slot, num)
            self._escribir(b, 'alto', slot, stride)
            self._escribir(b, 'largo', slot, largo)

    def emitir_extraer_bitmap(self, b, slot, dst_base):
        """Copia la carga util del slot al array reversible `dst_base`."""
        with self.reserva(b, 14) as w:
            largo, i, cnt, flat, v, base_slot, aux, t1, t2 = w[:9]
            self._leer(b, 'largo', slot, largo)
            self._offset_slot(b, slot, base_slot, aux, t1)
            b.clear(i)
            b.clear(cnt)
            b.copy(largo, cnt, aux)
            def copia():
                _copia(b, flat, base_slot, aux)
                _suma_a(b, flat, i, aux)
                self._leer(b, 'payload', flat, v)
                indice.escribir_idx(b, corredor=self.corredor,
                                    base=int(dst_base), idx=i, val=v,
                                    tmp=self.c('IDX_TMP'))
                b.add(i, 1)
                b.sub(cnt, 1)
            b.while_(cnt, copia)

    def emitir_contar_estado(self, b):
        """Emite a stdout ACIERTOS, FALLOS, SLOT, HIT (4 valores)."""
        for nombre in ('ACIERTOS', 'FALLOS', 'SLOT', 'HIT'):
            b.out_cell(self.c(nombre))


def emitir_reproducir_lista(b, C, slot, al_rect):
    """Recorre la lista cacheada del slot y llama a ``al_rect(...)``.

    API de integracion con el modelo de pintado del lector: ``al_rect`` recibe
    siete celdas BF ya cargadas (x0, y0, x1, y1, r, g, bl) y debe pintarlas o
    apendarlas a la lista de formas del lector.  No depende de
    ``color_alfa.Marco`` ni de un framebuffer concreto, de modo que el mismo
    formato tipo 2 (registros de ``stride`` = 7 celdas) sirve para el modelo de
    slots de ``lector.py``.  Coste: O(num_rects * 7) lecturas indexadas.
    """
    with C.reserva(b, 34) as w:
        base_slot, num, stride, flat, k, cnt, off = w[:7]
        campos = w[7:14]
        aux, tmp = w[21], w[22]
        b.clear(tmp)
        b.clear(w[23])
        C._offset_slot(b, slot, base_slot, aux, tmp)
        # Solo las listas (tipo 2) se reproducen con este contrato.
        C._leer(b, 'ancho', slot, num)
        C._leer(b, 'alto', slot, stride)
        b.clear(off)
        b.clear(k)
        b.clear(cnt)
        _copia(b, cnt, num, tmp)
        leidos = [C.g(120 + j) for j in range(7)]

        def una():
            for j in range(7):
                _copia(b, flat, base_slot, aux)
                b.clear(w[23])
                b.copy(off, w[23], aux)
                if j:
                    b.add(w[23], j)
                _suma_a(b, flat, w[23], aux)
                C._leer(b, 'payload', flat, leidos[j])
            al_rect(*leidos)
            b.add(off, 7)
            b.sub(cnt, 1)

        b.while_(cnt, una)


def _hubo_cierre(c):
    return c


class CacheFormasPython:
    """Gemelo Python de ``CacheFormas`` para preparse, pruebas y analisis.

    Mantiene hasta ``n_slots`` entradas con politica ``lru`` o ``fifo`` y
    contadores ``aciertos``/``fallos``.  Cada entrada guarda ``tipo`` (1
    bitmap RGB, 2 lista de registros de ``stride`` celdas) y una lista/tupla
    de enteros.  Sirve para estimar tasas de acierto y memoria de los Forms de
    un PDF antes de ejecutar BF, y para comparar el resultado con el cache BF.
    """

    def __init__(self, n_slots=8, cap=16384, politica='lru'):
        assert n_slots >= 1 and cap >= 1 and politica in ('lru', 'fifo')
        self.n_slots = int(n_slots)
        self.cap = int(cap)
        self.politica = politica
        self.entradas = {}
        self.orden = []
        self.aciertos = 0
        self.fallos = 0
        # Claves comprimidas en 48 bits -> tupla de 6 bytes (índice inverso).
        self._compactas = {}
        self._por_compacta = {}

    @staticmethod
    def compactar_clave(clave):
        """Normaliza una clave (bytes6, secuencia o int48) a entero de 48 bits."""
        if isinstance(clave, int):
            if not 0 <= clave < (1 << 48):
                raise ValueError('clave compacta fuera de 48 bits')
            return clave
        return empaquetar_clave(tuple(clave))

    def _normalizar(self, clave):
        compacta = self.compactar_clave(clave)
        tupla = self._compactas.get(compacta)
        if tupla is None:
            if isinstance(clave, int):
                tupla = desempaquetar_clave(clave)
            else:
                tupla = tuple(int(b) & 0xFF for b in clave)
            self._compactas[compacta] = tupla
        return tupla, compacta

    def _desalojar(self):
        while len(self.entradas) >= self.n_slots:
            victima = self.orden.pop(0)
            ent = self.entradas.pop(victima, None)
            if ent is not None:
                self._por_compacta.pop(ent.get('clave_compacta'), None)

    def buscar(self, clave, tocar=True):
        clave_t, compacta = self._normalizar(clave)
        ent = self.entradas.get(clave_t)
        if ent is None and isinstance(clave, int):
            ent = self._por_compacta.get(compacta)
            if ent is not None:
                clave_t = ent.get('clave')
        if ent is not None:
            self.aciertos += 1
            if tocar and self.politica == 'lru':
                self.orden.remove(clave_t)
                self.orden.append(clave_t)
            return ent
        return None

    def buscar_compacta(self, clave_compacta):
        """Atajo: busca por el entero de 48 bits devuelto por ``compactar_clave``."""
        return self.buscar(self.compactar_clave(clave_compacta))

    def guardar(self, clave, tipo, datos, ancho=0, alto=0):
        clave_t, compacta = self._normalizar(clave)
        datos = list(datos)
        if len(datos) > self.cap:
            return False
        if clave_t in self.entradas:
            self.orden.remove(clave_t)
            ent_vieja = self.entradas.pop(clave_t, None)
            if ent_vieja is not None:
                self._por_compacta.pop(ent_vieja.get('clave_compacta'), None)
        self.fallos += 1
        self._desalojar()
        ent = {
            'tipo': int(tipo), 'datos': datos, 'ancho': int(ancho),
            'alto': int(alto), 'largo': len(datos), 'clave': clave_t,
            'clave_compacta': compacta,
        }
        self.entradas[clave_t] = ent
        self._por_compacta[compacta] = ent
        self._compactas[compacta] = clave_t
        self.orden.append(clave_t)
        return True

    def memoria_celdas(self):
        """Celdas de 64 bits que ocupa la configuracion (estimacion).

        En BF las claves ocupan 6 celdas por slot (una por byte).  La versión
        compacta (48 bits en una celda lógica) ahorraría 5 celdas por slot;
        se documenta aquí para preparse sin cambiar la disposición BF.
        """
        escalares = 9 + 6 + 128 + 128
        corredor = self.n_slots * self.cap
        meta = (6 + 6) * self.n_slots
        payload = self.n_slots * self.cap
        return escalares + corredor + meta + payload + 16

    def memoria_celdas_compacta(self):
        """Estimación si las claves se guardan comprimidas (1 celda/slot)."""
        return self.memoria_celdas() - 5 * self.n_slots

    def estadisticas(self):
        return {'aciertos': self.aciertos, 'fallos': self.fallos,
                'entradas': len(self.entradas),
                'celdas': self.memoria_celdas(),
                'celdas_claves_compactas': self.memoria_celdas_compacta(),
                'mib': self.memoria_celdas() * 8 / (1 << 20)}


def _clave_baldosa(baldosa):
    ident = int(baldosa.id) & 0xFFFF
    tw = int(baldosa.tw) & 0xFF
    th = int(baldosa.th) & 0xFF
    ox = int(baldosa.ox) & 0xFF
    oy = int(baldosa.oy) & 0xFF
    return (ident & 0xFF, (ident >> 8) & 0xFF, tw, th, ox, oy)


class BaldosaBF:
    """Patron de teselado axis-aligned para el prototipo BF.

    La celda proyectada mide `tw` x `th` pixeles de dispositivo y el origen de
    fase es `(ox, oy)`: el pixel de pagina (x, y) muestrea la baldosa en
    `((x + ox) mod tw, (y + oy) mod th)`.  `ops` es una lista ordenada de
    rellenos: `rect(x0, y0, x1, y1, color)` en coordenadas de la baldosa o
    `hijo(x0, y0, x1, y1, hija)` que mosaiquea la patron hija (con su propio
    `tw`, `th`, `ox`, `oy` en pixeles de la baldosa padre) dentro del rect.
    Si el tamano proyectado de la hija es menor que `umbral` o se supera
    `max_prof`, se rellena con `hija.medio()` (color medio precalculado por
    `calcular_medio`, recurrencia de areas).
    """

    def __init__(self, id, tw, th, fondo=(255, 255, 255), ox=0, oy=0):
        assert tw >= 1 and th >= 1
        self.id = int(id)
        self.tw = int(tw)
        self.th = int(th)
        self.fondo = tuple(int(c) & 0xFF for c in fondo)
        self.ox = int(ox) % self.tw
        self.oy = int(oy) % self.th
        self.ops = []
        self._medio = None

    def rect(self, x0, y0, x1, y1, color):
        """Anade un relleno solido en coordenadas de la baldosa."""
        self.ops.append(('rect', int(x0), int(y0), int(x1), int(y1),
                         tuple(int(c) & 0xFF for c in color)))
        return self

    def hijo(self, x0, y0, x1, y1, hija):
        """Anade un relleno con el patron hijo `hija` en el rect dado."""
        self.ops.append(('hijo', int(x0), int(y0), int(x1), int(y1), hija))
        return self

    def medio(self):
        """Color medio RGB de la baldosa por recurrencia exacta de areas."""
        if self._medio is not None:
            return self._medio
        xs = {0, self.tw}
        ys = {0, self.th}
        for op in self.ops:
            xs.add(max(0, min(self.tw, op[1])))
            xs.add(max(0, min(self.tw, op[3])))
            ys.add(max(0, min(self.th, op[2])))
            ys.add(max(0, min(self.th, op[4])))
        xs = sorted(xs)
        ys = sorted(ys)
        tot = [0.0, 0.0, 0.0]
        area = 0
        for iy in range(len(ys) - 1):
            for ix in range(len(xs) - 1):
                x0, x1 = xs[ix], xs[ix + 1]
                y0, y1 = ys[iy], ys[iy + 1]
                cx = (x0 + x1) / 2.0
                cy = (y0 + y1) / 2.0
                col = self.fondo
                for op in self.ops:
                    if op[1] <= cx < op[3] and op[2] <= cy < op[4]:
                        if op[0] == 'rect':
                            col = op[5]
                        else:
                            col = op[5].medio()
                a = (x1 - x0) * (y1 - y0)
                area += a
                for k in range(3):
                    tot[k] += col[k] * a
        self._medio = tuple(int(round(t / area)) for t in tot)
        return self._medio



def emitir_pintar_rect_runtime(b, C, M, x0, y0, x1, y1, r, g, bl):
    """Rellena en M.fb un rectangulo runtime [x0,x1)x[y0,y1) opaco Normal.

    Las coordenadas y el color son celdas BF (0..W/H y 0..255); recorta a la
    pagina.  Escribe RGBA premultiplicado; usa el framebuffer de color_alfa.
    """
    with C.reserva(b, 40) as w:
        fx0, fy0, fx1, fy1 = w[0:4]
        cw, ch, Wcell = w[4:7]
        xcnt, ycnt, rowpix, idx, val = w[7:12]
        fl, t1, t2, u, aux = w[12:17]
        z1, z2, z3, z4, z5 = w[17:22]
        width, cnt, flag, tmp = w[22:26]
        b.set(cw, M.W)
        b.set(ch, M.H)
        b.set(Wcell, M.W)
        _copia(b, fx0, x0, aux)
        _copia(b, fy0, y0, aux)
        _copia(b, fx1, x1, aux)
        _copia(b, fy1, y1, aux)
        for limite, celda in ((cw, fx1), (ch, fy1)):
            _lt_var(b, limite, celda, fl, z1, z2, z3, z4, z5)
            b.if_nonzero(fl, lambda: _copia(b, celda, limite, aux), tmp)
        b.set(flag, 1)
        _lt_var(b, fx0, fx1, fl, z1, z2, z3, z4, z5)
        b.if_zero(fl, lambda: b.clear(flag), tmp)
        _lt_var(b, fy0, fy1, fl, z1, z2, z3, z4, z5)
        b.if_zero(fl, lambda: b.clear(flag), tmp)

        def rellenar():
            _copia(b, width, fx1, aux)
            _resta_var(b, width, fx0, t1, aux)
            b.clear(rowpix)
            b.clear(cnt)
            _copia(b, cnt, fy0, aux)
            b.while_(cnt, lambda: (b.add(rowpix, M.W), b.sub(cnt, 1)))
            _suma_a(b, rowpix, fx0, aux)
            _copia(b, ycnt, fy1, aux)
            _resta_var(b, ycnt, fy0, t1, aux)

            def fila():
                _copia(b, idx, rowpix, aux)
                _copia(b, cnt, rowpix, aux)
                b.clear(idx)
                b.while_(cnt, lambda: (b.add(idx, 4), b.sub(cnt, 1)))
                _copia(b, xcnt, width, aux)

                def pixel():
                    _copia(b, val, r, aux)
                    co.idx_set(b, M, M.fb, idx, val)
                    b.add(idx, 1)
                    _copia(b, val, g, aux)
                    co.idx_set(b, M, M.fb, idx, val)
                    b.add(idx, 1)
                    _copia(b, val, bl, aux)
                    co.idx_set(b, M, M.fb, idx, val)
                    b.add(idx, 1)
                    b.set(val, 255)
                    co.idx_set(b, M, M.fb, idx, val)
                    b.add(idx, 1)
                    b.sub(xcnt, 1)

                b.while_(xcnt, pixel)
                b.add(rowpix, M.W)
                b.sub(ycnt, 1)

            b.while_(ycnt, fila)

        b.if_nonzero(flag, rellenar, tmp)


def emitir_transformar_lista(b, C, src_base, dst_base, num, a, d, e, f):
    """Transforma axis-aligned una lista de rectangulos (x'=a*x+e, y'=d*y+f).

    Cada registro tiene 7 celdas (x0,y0,x1,y1,r,g,b).  `src_base` y
    `dst_base` son las celdas del elemento 0 de arrays reversibles; `num` es
    una celda con el numero de formas; `a,d,e,f` son celdas con la matriz
    (enteros no negativos pequenos en el prototipo).
    """
    with C.reserva(b, 30) as w:
        i, cnt, k, campo, off, v = w[:6]
        x0, y0, x1, y1 = w[6:10]
        r, g, bl = w[10:13]
        out, tmp, t1, t2, cntm, oi, oj = w[13:20]
        b.clear(off)
        b.clear(i)
        b.clear(cnt)
        _copia(b, cnt, num, tmp)

        def una_forma():
            for j in range(7):
                _copia(b, campo, off, tmp)
                if j:
                    b.add(campo, j)
                indice.leer_idx(b, corredor=C.corredor, base=int(src_base),
                                idx=campo, out=out, tmp=C.c('IDX_TMP'))
                _copia(b, w[20 + j], out, tmp)
            xx0, yy0, xx1, yy1 = w[20], w[21], w[22], w[23]
            rr, gg, bb = w[24], w[25], w[26]

            def muladd(dst, src, mat, despl, caux):
                _mul_var(b, dst, src, mat, cntm, caux)
                _suma_a(b, dst, despl, caux)

            muladd(out, xx0, a, e, tmp)
            indice.escribir_idx(b, corredor=C.corredor, base=int(dst_base),
                                idx=off, val=out, tmp=C.c('IDX_TMP'))
            muladd(out, yy0, d, f, tmp)
            _copia(b, campo, off, tmp)
            b.add(campo, 1)
            indice.escribir_idx(b, corredor=C.corredor, base=int(dst_base),
                                idx=campo, val=out, tmp=C.c('IDX_TMP'))
            muladd(out, xx1, a, e, tmp)
            _copia(b, campo, off, tmp)
            b.add(campo, 2)
            indice.escribir_idx(b, corredor=C.corredor, base=int(dst_base),
                                idx=campo, val=out, tmp=C.c('IDX_TMP'))
            muladd(out, yy1, d, f, tmp)
            _copia(b, campo, off, tmp)
            b.add(campo, 3)
            indice.escribir_idx(b, corredor=C.corredor, base=int(dst_base),
                                idx=campo, val=out, tmp=C.c('IDX_TMP'))
            _copia(b, campo, off, tmp)
            b.add(campo, 4)
            indice.escribir_idx(b, corredor=C.corredor, base=int(dst_base),
                                idx=campo, val=rr, tmp=C.c('IDX_TMP'))
            _copia(b, campo, off, tmp)
            b.add(campo, 5)
            indice.escribir_idx(b, corredor=C.corredor, base=int(dst_base),
                                idx=campo, val=gg, tmp=C.c('IDX_TMP'))
            _copia(b, campo, off, tmp)
            b.add(campo, 6)
            indice.escribir_idx(b, corredor=C.corredor, base=int(dst_base),
                                idx=campo, val=bb, tmp=C.c('IDX_TMP'))
            b.add(off, 7)
            b.sub(cnt, 1)

        b.while_(cnt, una_forma)


def emitir_dibujar_lista(b, C, M, slot):
    """Dibuja en M.fb la lista de rectangulos almacenada en el slot cache."""
    with C.reserva(b, 34) as w:
        base_slot, num, stride, flat, k, cnt, off = w[:7]
        campos = w[7:14]
        x0, y0, x1, y1, r, g, bl = w[14:21]
        aux, tmp, t1, t2, c1, c2, c3 = w[21:28]
        C._offset_slot(b, slot, base_slot, aux, tmp)
        C._leer(b, 'ancho', slot, num)
        C._leer(b, 'alto', slot, stride)
        b.clear(off)
        b.clear(k)
        b.clear(cnt)
        _copia(b, cnt, num, tmp)

        def una():
            for j in range(7):
                _copia(b, flat, base_slot, aux)
                _copia(b, c1, off, aux)
                if j:
                    b.add(c1, j)
                _suma_a(b, flat, c1, aux)
                C._leer(b, 'payload', flat, campos[j])
            emitir_pintar_rect_runtime(b, C, M, campos[0], campos[1],
                                       campos[2], campos[3], campos[4],
                                       campos[5], campos[6])
            b.add(off, 7)
            b.sub(cnt, 1)

        b.while_(cnt, una)


def _recortar_rect(op, tw, th):
    rx0 = max(0, min(tw, op[1]))
    ry0 = max(0, min(th, op[2]))
    rx1 = max(0, min(tw, op[3]))
    ry1 = max(0, min(th, op[4]))
    return rx0, ry0, rx1, ry1


def _volcar_rect_solido(b, C, base_slot, flat, val, aux, x0, y0, x1, y1,
                        tw, color):
    for y in range(y0, y1):
        for x in range(x0, x1):
            off = 3 * (y * tw + x)
            for c in range(3):
                _copia(b, flat, base_slot, aux)
                if off + c:
                    b.add(flat, off + c)
                b.set(val, color[c])
                C._escribir(b, 'payload', flat, val)


def _renderizar_baldosa(b, C, baldosa, slot, umbral, prof, max_prof):
    tw, th = baldosa.tw, baldosa.th
    with C.reserva(b, 14) as w:
        base_slot, flat, val, aux, tmp, cflat, cbase, child_slot = w[:8]
        C._offset_slot(b, slot, base_slot, aux, tmp)
        for op in baldosa.ops:
            rx0, ry0, rx1, ry1 = _recortar_rect(op, tw, th)
            if rx0 >= rx1 or ry0 >= ry1:
                continue
            if op[0] == 'rect':
                _volcar_rect_solido(b, C, base_slot, flat, val, aux,
                                    rx0, ry0, rx1, ry1, tw, op[5])
                continue
            h = op[5]
            usa_medio = (max(h.tw, h.th) < umbral or
                         prof + 1 > max_prof)
            if usa_medio:
                _volcar_rect_solido(b, C, base_slot, flat, val, aux,
                                    rx0, ry0, rx1, ry1, tw, h.medio())
                continue
            _obtener_baldosa(b, C, h, child_slot, umbral, prof + 1,
                             max_prof)
            C._offset_slot(b, child_slot, cbase, aux, tmp)
            for y in range(ry0, ry1):
                for x in range(rx0, rx1):
                    cx = (x + h.ox) % h.tw
                    cy = (y + h.oy) % h.th
                    poff = 3 * (y * tw + x)
                    coff = 3 * (cy * h.tw + cx)
                    for c in range(3):
                        _copia(b, cflat, cbase, aux)
                        if coff + c:
                            b.add(cflat, coff + c)
                        C._leer(b, 'payload', cflat, val)
                        _copia(b, flat, base_slot, aux)
                        if poff + c:
                            b.add(flat, poff + c)
                        C._escribir(b, 'payload', flat, val)


def _obtener_baldosa(b, C, baldosa, out_slot, umbral, prof, max_prof):
    assert prof <= 3
    nuevo = C.g(prof * 24 + 0)
    celda = C.g(prof * 24 + 1)
    b.clear(nuevo)
    C.cargar_clave(b, _clave_baldosa(baldosa))
    C.emitir_buscar(b)
    with C.reserva(b, 6) as z:
        h, aux = z[0], z[1]
        _copia(b, h, C.c('HIT'), aux)

        def miss():
            C.emitir_asignar(b)
            b.set(nuevo, 1)

        b.if_zero(h, miss, z[2])
        _copia(b, out_slot, C.c('SLOT'), aux)
        _copia(b, h, nuevo, aux)

        def construir():
            with C.reserva(b, 6) as y:
                v = y[0]
                b.set(v, 1)
                C._escribir(b, 'tipo', out_slot, v)
                b.set(v, baldosa.tw)
                C._escribir(b, 'ancho', out_slot, v)
                b.set(v, baldosa.th)
                C._escribir(b, 'alto', out_slot, v)
                b.set(v, 3 * baldosa.tw * baldosa.th)
                C._escribir(b, 'largo', out_slot, v)
            _renderizar_baldosa(b, C, baldosa, out_slot, umbral, prof,
                                max_prof)

        b.if_nonzero(h, construir, celda)


def emitir_pintar_baldosa(b, C, M, baldosa, x0=0, y0=0, x1=None, y1=None,
                          umbral=1, max_prof=2):
    """Pinta `baldosa` en M.fb sobre [x0,x1)x[y0,y1) con cache de baldosa.

    `x0,y0,x1,y1` son constantes de dispositivo dentro de la pagina.  El
    motor consulta el cache por `(id, tw, th, ox, oy)`; en el fallo construye
    la baldosa en el slot (rellenando su bitmap RGB) y en el acierto la
    reutiliza.  `umbral` corta el descenso a patrones hijos cuyo max(tw,th)
    sea menor; `max_prof` limita la profundidad (0..3).  El volcado a la
    pagina esta desplegado por pixel (prototipo para regiones pequenas).
    """
    if x1 is None:
        x1 = M.W
    if y1 is None:
        y1 = M.H
    assert 0 <= x0 < x1 <= M.W and 0 <= y0 < y1 <= M.H
    assert 0 <= max_prof <= 3
    root_slot = C.g(120)
    _obtener_baldosa(b, C, baldosa, root_slot, umbral, 0, max_prof)
    tw, th = baldosa.tw, baldosa.th
    with C.reserva(b, 12) as w:
        base_slot, flat, val, idx, aux, tmp = w[:6]
        C._offset_slot(b, root_slot, base_slot, aux, tmp)
        for y in range(y0, y1):
            ty = (y + baldosa.oy) % th
            for x in range(x0, x1):
                tx = (x + baldosa.ox) % tw
                off = 3 * (ty * tw + tx)
                _copia(b, flat, base_slot, aux)
                if off:
                    b.add(flat, off)
                fb = 4 * (y * M.W + x)
                for c in range(3):
                    C._leer(b, 'payload', flat, val)
                    b.set(idx, fb + c)
                    co.idx_set(b, M, M.fb, idx, val)
                    if c < 2:
                        b.add(flat, 1)
                b.set(val, 255)
                b.set(idx, fb + 3)
                co.idx_set(b, M, M.fb, idx, val)


def pintar_baldosa_ref(baldosa, W, H, x0=0, y0=0, x1=None, y1=None,
                       umbral=1, max_prof=2, fondo_pagina=(255, 255, 255)):
    """Referencia Python del prototipo BF de baldosas (mismas reglas)."""
    if x1 is None:
        x1 = W
    if y1 is None:
        y1 = H
    pag = [list(fondo_pagina) for _ in range(W * H)]

    def evaluar(pat, px, py, prof):
        if prof > 0 and (max(pat.tw, pat.th) < umbral or prof > max_prof):
            return pat.medio()
        tx = (px + pat.ox) % pat.tw
        ty = (py + pat.oy) % pat.th
        col = pat.fondo
        for op in pat.ops:
            if op[0] == 'rect':
                if op[1] <= tx < op[3] and op[2] <= ty < op[4]:
                    col = op[5]
            else:
                if op[1] <= tx < op[3] and op[2] <= ty < op[4]:
                    col = evaluar(op[5], tx, ty, prof + 1)
        return col

    for y in range(y0, y1):
        for x in range(x0, x1):
            pag[y * W + x] = tuple(evaluar(baldosa, x, y, 0))
    return [c for px in pag for c in (*px, 255)]


def identidad():
    """Matriz afín identidad (a, b, c, d, e, f)."""
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def trasladar(tx, ty):
    """Matriz de traslación."""
    return (1.0, 0.0, 0.0, 1.0, float(tx), float(ty))


def escalar(sx, sy=None):
    """Matriz de escala (uniforme si sy es None)."""
    if sy is None:
        sy = sx
    return (float(sx), 0.0, 0.0, float(sy), 0.0, 0.0)


def rotar(grados):
    """Matriz de rotación en grados (Y hacia abajo en el modelo)."""
    import math
    r = math.radians(grados)
    c, s = math.cos(r), math.sin(r)
    return (c, s, -s, c, 0.0, 0.0)


def componer(A, B):
    """Devuelve A ∘ B: aplica B y luego A (convención PDF)."""
    a1, b1, c1, d1, e1, f1 = A
    a2, b2, c2, d2, e2, f2 = B
    return (a1 * a2 + c1 * b2,
            b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2,
            b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1,
            b1 * e2 + d1 * f2 + f1)


def aplicar(M, x, y):
    """Transforma el punto (x, y) por la matriz afín M."""
    a, b, c, d, e, f = M
    return (a * x + c * y + e, b * x + d * y + f)


def _max_abs_matriz(M):
    return max(abs(float(v)) for v in M)


def _escala_binaria(M):
    """Devuelve (e, N) con M = 2**e · N y max|N| en [0.5, 1) (o (0,M,0))."""
    import math
    m = _max_abs_matriz(M)
    if m == 0.0 or not math.isfinite(m):
        return 0, tuple(float(v) for v in M)
    mant, e = math.frexp(m)
    N = tuple(math.ldexp(float(v), -e) for v in M)
    return e, N


def _componer_directa(A, B):
    a1, b1, c1, d1, e1, f1 = A
    a2, b2, c2, d2, e2, f2 = B
    return (a1 * a2 + c1 * b2,
            b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2,
            b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1,
            b1 * e2 + d1 * f2 + f1)


def _todo_finito(M):
    import math
    return all(math.isfinite(v) for v in M)


def invertir(M):
    """Inversa de una matriz afín no singular (robusta ante escalas enormes).

    Para escalas moderadas usa la fórmula directa de siempre.  Si la matriz
    tiene entradas enormes o ínfimas (p. ej. ~1e20 o 1e±200) se normaliza
    por una potencia de dos (`frexp`/`ldexp`) de modo que el determinante
    no desborde ni se anule por underflow: M = 2**e·N y la
    inversa lineal es N^-1/2**e, con la traslación de N^-1 intacta.
    """
    import math
    a, b, c, d, e, f = (float(v) for v in M)
    m = max(abs(a), abs(b), abs(c), abs(d), abs(e), abs(f))
    if m == 0.0 or not math.isfinite(m):
        raise ZeroDivisionError('matriz afín singular')
    det = a * d - b * c
    if det != 0.0 and math.isfinite(det) and 1e-100 <= m <= 1e100:
        ia = d / det
        ib = -b / det
        ic = -c / det
        idd = a / det
        return (ia, ib, ic, idd, -ia * e - ic * f, -ib * e - idd * f)
    ex, N = _escala_binaria(M)
    na, nb, nc, nd, ne, nf = N
    ndet = na * nd - nb * nc
    if ndet == 0.0 or not math.isfinite(ndet):
        raise ZeroDivisionError('matriz afín singular')
    ia = nd / ndet
    ib = -nb / ndet
    ic = -nc / ndet
    idd = na / ndet
    t_e = -ia * ne - ic * nf
    t_f = -ib * ne - idd * nf
    # M = 2**e N => M^-1 lineal = N^-1 lineal * 2**-e; traslación = N^-1_t
    try:
        lin = (math.ldexp(ia, -ex), math.ldexp(ib, -ex),
               math.ldexp(ic, -ex), math.ldexp(idd, -ex))
    except OverflowError:
        lin = tuple(math.copysign(float('inf'), v) if v else 0.0
                    for v in (ia, ib, ic, idd))
    if not all(math.isfinite(v) for v in (*lin, t_e, t_f)):
        raise ZeroDivisionError('matriz afín singular o no representable')
    return (lin[0], lin[1], lin[2], lin[3], t_e, t_f)


def tamano_proyectado(M, ancho, alto):
    """Mayor longitud proyectada de los vectores (ancho,0) y (0,alto).

    Normaliza la parte lineal con `frexp`/`ldexp` para no desbordar ni
    perder el resultado por underflow cuando M tiene escalas extremas.
    """
    import math
    a, b, c, d = (float(v) for v in M[:4])
    m = max(abs(a), abs(b), abs(c), abs(d))
    if m == 0.0 or not math.isfinite(m):
        return 0.0 if m == 0.0 else float('inf')
    if 1e-100 <= m <= 1e100:
        ux, uy = a * ancho, b * ancho
        vx, vy = c * alto, d * alto
        return max(math.hypot(ux, uy), math.hypot(vx, vy))
    mant, ex = math.frexp(m)
    na = math.ldexp(a, -ex)
    nb = math.ldexp(b, -ex)
    nc = math.ldexp(c, -ex)
    nd = math.ldexp(d, -ex)
    ux = na * ancho
    uy = nb * ancho
    vx = nc * alto
    vy = nd * alto
    try:
        val = max(math.hypot(ux, uy), math.hypot(vx, vy))
        return math.ldexp(val, ex)
    except OverflowError:
        return float('inf')


def descomponer_exponente(M, base=10.0):
    """Normaliza una matriz enorme a (exponente, matriz de mantisas).

    Devuelve (e, N) con M = base**e · N (las seis entradas escaladas por
    base**-e) de modo que el máximo |entrada| de N queda en [1, base) para
    una base > 1 (p. ej. 6e19 -> e=19, mantisa 6.0).  En BF la matriz se
    guarda como mantisas Q16.16 + exponente entero compartido; al
    descender por un hijo con matriz 0.1·R se resta 1 al exponente y se gira
    la mantisa, sin desbordar Q16.16 ni invertir 1.6e-20.
    """
    import math
    if base <= 0 or base == 1:
        raise ValueError('base debe ser > 0 y distinta de 1')
    vals = tuple(float(v) for v in M)
    m = _max_abs_matriz(vals)
    if m == 0.0 or not math.isfinite(m):
        return (0, vals)
    # log10(m)/log10(base) puede perder exactitud en potencias exactas;
    # se ajusta el exponente para que el máximo de N caiga en [1, base).
    e = int(math.floor(math.log(m, base)))
    N = None
    for _ in range(4):
        try:
            escala = base ** (-e)
            N = tuple(v * escala for v in vals)
        except OverflowError:
            N = tuple(float('inf') if v else 0.0 for v in vals)
        mN = _max_abs_matriz(N)
        if mN < 1.0 and math.isfinite(mN):
            e -= 1
            continue
        if mN >= base and math.isfinite(mN):
            e += 1
            continue
        break
    if N is None:
        N = vals
    return (e, N)


def componer(A, B):
    """Devuelve A ∘ B: aplica B y luego A (convención PDF).

    Para matrices de escala moderada es la fórmula directa de siempre.  Si
    alguna entrada es enorme o ínfima se normaliza por potencias de dos para
    evitar desbordes/underflows espurios en composiciones encadenadas:
    A = 2**eA·NA, B = 2**eB·NB; las entradas lineales se multiplican por
    2**(eA+eB), la traslación de B por 2**(eA+eB) y la de A por 2**eA.
    """
    import math
    A = tuple(float(v) for v in A)
    B = tuple(float(v) for v in B)
    mA = _max_abs_matriz(A)
    mB = _max_abs_matriz(B)
    if (mA <= 1e100 and mB <= 1e100 and
            (mA >= 1e-100 or mA == 0.0) and (mB >= 1e-100 or mB == 0.0)):
        C = _componer_directa(A, B)
        if _todo_finito(C):
            return C
    eA, NA = _escala_binaria(A)
    eB, NB = _escala_binaria(B)
    C = _componer_directa(NA, NB)
    # C contiene L_A L_B, L_A t_B + t_A.  Corregir t_A: directa la escala
    # por 2**(eA+eB), pero la traslación de A solo por 2**eA.
    tA = (NA[4], NA[5])
    try:
        lin = tuple(math.ldexp(C[i], eA + eB) for i in range(4))
        tB_parte = (math.ldexp(C[4], eA + eB),
                    math.ldexp(C[5], eA + eB))
        tA_parte = (math.ldexp(tA[0], eA), math.ldexp(tA[1], eA))
        return (*lin, tB_parte[0] + tA_parte[0],
                tB_parte[1] + tA_parte[1])
    except OverflowError:
        return tuple(float('inf') if abs(v) > 0 else 0.0
                     for v in C)


def _cuantizar(v, paso):
    return int(round(v / paso))


def clave_bytes(objeto, matriz, ancho, alto, nivel=0, extra=0):
    """Clave determinista de 6 bytes para (objeto, matriz/tamaño cuantizados).

    Cuantiza traslaciones a 1/4 de unidad, coeficientes lineales a 1/64 y el
    tamaño proyectado a potencias de 1.25; mezcla los campos con splitmix64
    y devuelve 6 bytes (48 bits).  Para garantizar ausencia de colisiones en
    un documento concreto, usar `TablaClaves` en el preparse.
    """
    a, b, c, d, e, f = matriz
    import math
    tam = tamano_proyectado(matriz, ancho, alto)
    bucket = 0 if tam <= 0 else int(round(math.log(max(tam, 1e-9)) /
                                        math.log(1.25))) & 0xFFF
    campos = [int(objeto) & 0xFFFF,
              _cuantizar(a, 1 / 64), _cuantizar(b, 1 / 64),
              _cuantizar(c, 1 / 64), _cuantizar(d, 1 / 64),
              _cuantizar(e, 0.25), _cuantizar(f, 0.25),
              bucket, int(nivel) & 0xFFFF, int(extra) & 0xFFFF]
    h = 0x9E3779B97F4A7C15
    for v in campos:
        z = (v + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        z ^= z >> 31
        h = ((h ^ z) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    h &= (1 << 48) - 1
    return tuple((h >> (8 * i)) & 0xFF for i in range(6))


class TablaClaves:
    """Asignador inyectivo de claves de 6 bytes para el preparse."""

    def __init__(self):
        self._mapa = {}
        self._siguiente = 1

    def clave(self, objeto, matriz, ancho=0.0, alto=0.0, nivel=0, extra=0):
        """Clave única para la tupla cuantizada (sin colisiones)."""
        import math
        a, b, c, d, e, f = matriz
        tam = tamano_proyectado(matriz, ancho, alto)
        bucket = 0 if tam <= 0 else int(round(math.log(max(tam, 1e-9)) /
                                             math.log(1.25)))
        tup = (int(objeto), _cuantizar(a, 1 / 64), _cuantizar(b, 1 / 64),
               _cuantizar(c, 1 / 64), _cuantizar(d, 1 / 64),
               _cuantizar(e, 0.25), _cuantizar(f, 0.25), bucket,
               int(nivel), int(extra))
        if tup not in self._mapa:
            n = self._siguiente
            self._siguiente += 1
            self._mapa[tup] = tuple((n >> (8 * i)) & 0xFF for i in range(6))
        self._valores = getattr(self, '_valores', {})
        self._valores[self._mapa[tup]] = tup
        return self._mapa[tup]


class BaldosaRaster:
    """Baldosa RGB ya rasterizada y lista para copiar por módulo.

    `datos` es una lista plana de `ancho*alto` tuplas RGB (fila mayor, x
    dentro).  `color(x, y)` devuelve el color del píxel de dispositivo
    `(x, y)` usando los índices módulo las dimensiones de la baldosa.
    """

    def __init__(self, ancho, alto, datos, clave=None, origen=(0, 0)):
        self.ancho = int(ancho)
        self.alto = int(alto)
        self.tw = self.ancho
        self.th = self.alto
        self.datos = [tuple(int(c) & 0xFF for c in col) for col in datos]
        assert len(self.datos) == self.ancho * self.alto
        self.clave = clave
        self.origen = tuple(int(v) for v in origen)

    def color(self, x, y):
        tx = (int(x) + self.origen[0]) % self.ancho
        ty = (int(y) + self.origen[1]) % self.alto
        return self.datos[ty * self.ancho + tx]

    def copiar_a(self, salida, W, x0=0, y0=0, x1=None, y1=None):
        """Vuelca la baldosa en `salida` (lista W*H de tuplas RGB)."""
        if x1 is None:
            x1 = W
        if y1 is None:
            y1 = len(salida) // W
        for y in range(y0, y1):
            ty = (y + self.origen[1]) % self.alto
            base = ty * self.ancho
            fila = y * W
            for x in range(x0, x1):
                tx = (x + self.origen[0]) % self.ancho
                salida[fila + x] = self.datos[base + tx]
        return salida


class CacheBaldosas:
    """Caché LRU de baldosas rasterizadas (`BaldosaRaster`) por clave.

    La clave por defecto la construye `PatronTeselado.clave_baldosa`:
    identidad del patrón, matriz efectiva (cuantizada), tamaño proyectado,
    umbral y número de muestras.  Comparte formato con la caché BF
    (`CacheFormas`, clave de 6 bytes / `TablaClaves`) a nivel conceptual; en
    Python la clave es una tupla exacta para no introducir colisiones.
    """

    def __init__(self, n_slots=32, max_pixeles=4_000_000):
        self.n_slots = int(n_slots)
        self.max_pixeles = int(max_pixeles)
        self._entradas = {}
        self._orden = []
        self.aciertos = 0
        self.fallos = 0
        self.pixeles = 0

    def buscar(self, clave):
        if clave in self._entradas:
            self.aciertos += 1
            self._orden.remove(clave)
            self._orden.append(clave)
            return self._entradas[clave]
        return None

    def guardar(self, clave, baldosa):
        if self.n_slots <= 0:
            return baldosa
        if len(baldosa.datos) > self.max_pixeles:
            return baldosa
        if clave in self._entradas:
            self._orden.remove(clave)
            self.pixeles -= len(self._entradas[clave].datos)
        while len(self._orden) >= self.n_slots:
            vieja = self._orden.pop(0)
            self.pixeles -= len(self._entradas.pop(vieja).datos)
        self._entradas[clave] = baldosa
        self._orden.append(clave)
        self.pixeles += len(baldosa.datos)
        return baldosa

    def obtener(self, clave, constructor):
        b = self.buscar(clave)
        if b is not None:
            return b, True
        self.fallos += 1
        b = constructor()
        if b is not None and len(b.datos) <= self.max_pixeles:
            self.guardar(clave, b)
        return b, False

    def limpiar(self):
        self._entradas.clear()
        self._orden.clear()
        self.pixeles = 0

    def estadisticas(self):
        return {'aciertos': self.aciertos, 'fallos': self.fallos,
                'entradas': len(self._orden),
                'pixeles': self.pixeles,
                'slots': self.n_slots}


class PatronTeselado:
    """Patrón de teselado (PatternType 1) con contenido y patrones hijos.

    Coordenadas en espacio de patrón con Y hacia abajo (las mismas que el
    dispositivo a escala 1).  `bbox=(x0,y0,x1,y1)`, `xstep`, `ystep` y
    `matriz` es la /Matrix del patrón (de espacio de patrón a espacio de
    usuario).  Las operaciones se pintan en orden; cada una cubre un rect de
    espacio de patrón con color sólido o con un patrón hijo (cuya /Matrix se
    compone con la matriz efectiva actual).

    Extensiones runtime (v0.16):
      - `paint_type` (1 coloreado, 2 sin colorear) y `tiling_type` (1..3)
        se guardan y se validan; el relleno rellena el fondo del mosaico.
      - `color_medio` exacto por áreas (incluye el medio recursivo de los
        hijos; `areas_por_color` y `error_medio_aproximado` documentan el
        reparto y el error de la aproximación de hijos que cortan celdas).
      - `evaluar_punto` recorta al BBox, tolera matrices enormes o rotadas y
        corta a `color_medio` si el paso proyectado < `umbral`.
      - `descender_culling` desciende tantos niveles como haga falta (hasta
        `max_nivel`) comprobando que la ventana cae en una sola celda y en un
        hijo sin operaciones posteriores que la tapen.
      - `renderizar` usa `CacheBaldosas` + baldosas rasterizadas para
        matrices axis-aligned con periodos enteros, y descenso por regiones
        (quadtree con culling, corte subpíxel y color sólido) para giros,
        cizalladuras y zoom extremo.
    """

    def __init__(self, id, bbox, xstep, ystep, matriz=None,
                 paint_type=1, fondo=(255, 255, 255), tiling_type=1,
                 recursos=None):
        self.id = int(id)
        if len(bbox) < 4:
            raise ValueError('BBox requiere 4 números')
        x0, y0, x1, y1 = (float(v) for v in bbox[:4])
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        self.bbox = (x0, y0, x1, y1)
        self.xstep = float(xstep)
        self.ystep = float(ystep)
        if self.xstep == 0.0 or self.ystep == 0.0:
            raise ValueError('XStep/YStep no pueden ser cero')
        if self.xstep < 0.0:
            # El modelo asume paso positivo; un XStep negativo equivale a
            # desplazar la fase de la celda.  Se conserva el signo en la
            # transformación pero se normaliza el periodo de la cuadrícula.
            self._signo_x = -1.0
            self.xstep = -self.xstep
        else:
            self._signo_x = 1.0
        if self.ystep < 0.0:
            self._signo_y = -1.0
            self.ystep = -self.ystep
        else:
            self._signo_y = 1.0
        self.matriz = tuple(float(v) for v in (matriz or identidad()))
        self.paint_type = int(paint_type)
        if self.paint_type not in (1, 2):
            raise ValueError('PaintType %r no soportado' % paint_type)
        self.tiling_type = int(tiling_type)
        if self.tiling_type < 1 or self.tiling_type > 3:
            raise ValueError('TilingType %r no soportado' % tiling_type)
        self.fondo = tuple(int(c) & 0xFF for c in tuple(fondo)[:3])
        self.ops = []
        self._medio = None
        self.recursos = recursos if recursos is not None else {}
        self._cache_baldosas = None
        self._ultimo_error_medio = 0.0

    def pasos_efectivos(self):
        """Espaciado de repetición (XStep, YStep) en espacio de patrón.

        TilingType 1/2/3 se validan y se conservan en `self.tiling_type`.
        En este modelo vectorial exacto el teselado se evalúa en coordenadas
        continuas con celdas de tamaño (XStep, YStep) y recorte a BBox: las
        tres variantes coinciden matemáticamente.  La diferencia ISO 32000
        (ajuste de espaciado/no distorsión al ajustar a la rejilla de píxeles)
        solo aplica al rasterizador de baldosas BF, que redondea el periodo
        proyectado a píxeles enteros y conserva el BBox sin deformarlo.
        """
        return (self.xstep, self.ystep)

    # -- construcción de operaciones ------------------------------------
    def rect(self, x0, y0, x1, y1, color):
        """Añade un relleno sólido en coordenadas de patrón."""
        self.ops.append(('rect', float(x0), float(y0), float(x1), float(y1),
                         tuple(int(c) & 0xFF for c in tuple(color)[:3])))
        self._medio = None
        return self

    def hijo(self, x0, y0, x1, y1, patron):
        """Añade un relleno con el patrón hijo `patron`."""
        if not isinstance(patron, PatronTeselado):
            raise TypeError('hijo debe ser PatronTeselado')
        self.ops.append(('hijo', float(x0), float(y0), float(x1), float(y1),
                         patron))
        self._medio = None
        return self

    def marco(self, x0, y0, x1, y1, grosor, color):
        """Añade un marco de trazo (4 bandas sólidas) dentro del rect."""
        g = float(grosor)
        self.rect(x0, y0, x1, y0 + g, color)
        self.rect(x0, y1 - g, x1, y1, color)
        self.rect(x0, y0 + g, x0 + g, y1 - g, color)
        self.rect(x1 - g, y0 + g, x1, y1 - g, color)
        return self

    # -- color medio y áreas --------------------------------------------
    def _celdas_medias(self, cache, _visitando):
        """Devuelve [(color, area)] de la rejilla exacta del BBox."""
        if _visitando is None:
            _visitando = set()
        if id(self) in _visitando:
            raise ValueError('ciclo de patrones')
        _visitando = _visitando | {id(self)}
        x0, y0, x1, y1 = self.bbox
        if x1 <= x0 or y1 <= y0:
            return []
        xs = {x0, x1}
        ys = {y0, y1}
        for op in self.ops:
            xs.add(max(x0, min(x1, op[1])))
            xs.add(max(x0, min(x1, op[3])))
            ys.add(max(y0, min(y1, op[2])))
            ys.add(max(y0, min(y1, op[4])))
        xs = sorted(xs)
        ys = sorted(ys)
        celdas = []
        for iy in range(len(ys) - 1):
            for ix in range(len(xs) - 1):
                xa, xb = xs[ix], xs[ix + 1]
                ya, yb = ys[iy], ys[iy + 1]
                cx = (xa + xb) / 2.0
                cy = (ya + yb) / 2.0
                col = self.fondo
                for op in self.ops:
                    if op[1] <= cx < op[3] and op[2] <= cy < op[4]:
                        if op[0] == 'rect':
                            col = op[5]
                        else:
                            col = op[5].color_medio(cache, _visitando)
                a = (xb - xa) * (yb - ya)
                if a > 0:
                    celdas.append((tuple(col), a))
        return celdas

    def color_medio(self, cache=None, _visitando=None):
        """Color medio RGB exacto por áreas y recurrencia de hijos.

        La rejilla incluye todas las aristas de las operaciones recortadas al
        BBox, así que para rellenos rectangulares el promedio es exacto.  Un
        hijo se pondera por el área de su rect dentro del BBox usando su
        propio color_medio recursivo; es exacto cuando el rect del hijo es
        múltiplo de su celda y una estimación si lo corta a medias (ver
        `error_medio_aproximado`).
        """
        if cache is None:
            cache = {}
        if self.id in cache:
            return cache[self.id]
        celdas = self._celdas_medias(cache, _visitando)
        if not celdas:
            res = tuple(self.fondo)
        else:
            area = sum(a for _, a in celdas)
            tot = [0.0, 0.0, 0.0]
            for col, a in celdas:
                for k in range(3):
                    tot[k] += col[k] * a
            res = tuple(int(round(t / area)) for t in tot) if area > 0 \
                else tuple(self.fondo)
        cache[self.id] = res
        return res

    def areas_por_color(self, cache=None):
        """Reparto de área del BBox por color: {rgb: fracción 0..1}."""
        if cache is None:
            cache = {}
        celdas = self._celdas_medias(cache, None)
        area = sum(a for _, a in celdas)
        out = {}
        if area <= 0:
            out[tuple(self.fondo)] = 1.0
            return out
        for col, a in celdas:
            out[col] = out.get(col, 0.0) + a / area
        return out

    def area_bbox(self):
        x0, y0, x1, y1 = self.bbox
        return max(0.0, x1 - x0) * max(0.0, y1 - y0)

    def error_medio_aproximado(self, cache=None):
        """Cota superior (0..255) del error de la media por hijos parciales.

        Para cada operación hijo cuyo rect no es un número entero de celdas
        hijas (en la orientación axis-aligned de su /Matrix), se supone que
        la media del hijo puede desviarse hasta el rango cromático de sus
        propios colores.  Un hijo alineado con su rejilla o un relleno
        sólido dan error 0.
        """
        if cache is None:
            cache = {}
        x0, y0, x1, y1 = self.bbox
        area_tot = self.area_bbox()
        if area_tot <= 0:
            return 0.0
        celdas = self._celdas_medias(cache, None)
        area = sum(a for _, a in celdas)
        if area <= 0:
            return 0.0
        error = 0.0
        for op in self.ops:
            if op[0] != 'hijo':
                continue
            h = op[5]
            rx0 = max(x0, min(x1, op[1]))
            ry0 = max(y0, min(y1, op[2]))
            rx1 = max(x0, min(x1, op[3]))
            ry1 = max(y0, min(y1, op[4]))
            if rx1 <= rx0 or ry1 <= ry0:
                continue
            hx0, hy0, hx1, hy1 = h.bbox
            ha = h.matriz
            alineado = abs(ha[1]) <= 1e-9 and abs(ha[2]) <= 1e-9
            exacto = False
            if alineado and ha[0] != 0 and ha[3] != 0:
                # Periodo de la celda hija en el espacio del padre.
                px = abs(ha[0]) * max(h.xstep, hx1 - hx0)
                py = abs(ha[3]) * max(h.ystep, hy1 - hy0)
                if px > 0 and py > 0:
                    exacto = (abs((rx1 - rx0) / px - round((rx1 - rx0) / px)) < 1e-9
                              and abs((ry1 - ry0) / py - round((ry1 - ry0) / py)) < 1e-9)
            if exacto:
                continue
            # Rango cromático del hijo (estimación conservadora por sus
            # colores directos y fondo).
            cols = {h.fondo}
            for hop in h.ops:
                if hop[0] == 'rect':
                    cols.add(hop[5])
            if len(cols) <= 1:
                continue
            rango = max(max(c) for c in cols) - min(min(c) for c in cols)
            error = max(error, float(rango))
        self._ultimo_error_medio = error
        return error

    # -- evaluación puntual ---------------------------------------------
    def _celda(self, xp, yp):
        import math
        x0, y0, _x1, _y1 = self.bbox
        kx = math.floor((xp - x0) / self.xstep)
        ky = math.floor((yp - y0) / self.ystep)
        return (xp - kx * self.xstep, yp - ky * self.ystep)

    def _dentro_bbox(self, lx, ly):
        x0, y0, x1, y1 = self.bbox
        return x0 <= lx < x1 and y0 <= ly < y1

    def evaluar_punto(self, x_dev, y_dev, M_dev, umbral=0.5, max_nivel=64,
                      cache_medias=None, stats=None, nivel=0):
        """Color RGB en el punto de dispositivo (x_dev, y_dev)."""
        if cache_medias is None:
            cache_medias = {}
        if stats is None:
            stats = {'niveles': 0, 'medios': 0}
        if nivel > max_nivel:
            if stats.get('niveles', 0) < max_nivel:
                stats['niveles'] = max_nivel
            return self.color_medio(cache_medias)
        if tamano_proyectado(M_dev, self.xstep, self.ystep) < umbral:
            stats['medios'] = stats.get('medios', 0) + 1
            if stats.get('niveles', 0) < min(nivel, max_nivel):
                stats['niveles'] = min(nivel, max_nivel)
            return self.color_medio(cache_medias)
        if stats.get('niveles', 0) < min(nivel + 1, max_nivel):
            stats['niveles'] = min(nivel + 1, max_nivel)
        try:
            inv = invertir(M_dev)
        except ZeroDivisionError:
            return self.color_medio(cache_medias)
        xp, yp = aplicar(inv, x_dev, y_dev)
        lx, ly = self._celda(xp, yp)
        if not self._dentro_bbox(lx, ly):
            return self.fondo
        col = self.fondo
        for op in self.ops:
            if op[1] <= lx < op[3] and op[2] <= ly < op[4]:
                if op[0] == 'rect':
                    col = op[5]
                else:
                    h = op[5]
                    m2 = componer(M_dev, h.matriz)
                    col = h.evaluar_punto(x_dev, y_dev, m2, umbral,
                                          max_nivel, cache_medias, stats,
                                          nivel + 1)
        return col

    # -- baldosas rasterizadas y caché ----------------------------------
    def clave_baldosa(self, M_dev, umbral=0.5, muestras=1):
        """Clave determinista de caché de la baldosa para esta M_dev."""
        vals = tuple(round(float(v), 9) for v in M_dev)
        return (self.id, id(self), vals, float(umbral), int(muestras))

    def periodo_axis(self, M_dev, tol=1e-7):
        """Devuelve (tw, th) enteros si M_dev es axis-aligned y periódica.

        Para una matriz con b,c≈0, el patrón es periódico en dispositivo con
        periodos `|a|·XStep` y `|d|·YStep`; la caché de baldosa sólo se usa
        si ambos periodos son enteros (dentro de `tol`) y >= 1 px.
        """
        import math
        a, b, c, d, _e, _f = M_dev
        if abs(b) > 1e-9 or abs(c) > 1e-9:
            return None
        px = abs(float(a)) * self.xstep
        py = abs(float(d)) * self.ystep
        if px < 1.0 - tol or py < 1.0 - tol:
            return None
        tw = int(round(px))
        th = int(round(py))
        if tw < 1 or th < 1:
            return None
        if abs(px - tw) > tol * max(1.0, px) or abs(py - th) > tol * max(1.0, py):
            return None
        return (tw, th)

    def rasterizar_baldosa(self, M_dev, umbral=0.5, max_nivel=64,
                           muestras=1, cache_baldosas=None, stats=None):
        """Rasteriza (o reutiliza de caché) una baldosa periódica.

        Devuelve `(BaldosaRaster, hit)`.  Si M_dev no es axis-aligned con
        periodos enteros devuelve `(None, False)`: el llamador debe usar el
        descenso por regiones o el evaluador puntual.
        """
        per = self.periodo_axis(M_dev)
        if per is None:
            return None, False
        tw, th = per
        if cache_baldosas is None:
            if self._cache_baldosas is None:
                self._cache_baldosas = CacheBaldosas()
            cache_baldosas = self._cache_baldosas
        clave = self.clave_baldosa(M_dev, umbral, muestras)
        if cache_baldosas.max_pixeles and tw * th > cache_baldosas.max_pixeles:
            return None, False
        cache_medias = {}

        def construir():
            datos = []
            cache_local = {}
            if stats is not None:
                stats.setdefault('niveles', 0)
                stats.setdefault('medios', 0)
            for j in range(th):
                for i in range(tw):
                    c = self.evaluar_punto(
                        i + 0.5, j + 0.5, M_dev, umbral, max_nivel,
                        cache_local, stats if stats is not None else None, 0)
                    datos.append(c)
            return BaldosaRaster(tw, th, datos, clave=clave)
        baldosa, hit = cache_baldosas.obtener(clave, construir)
        if stats is not None:
            stats['baldosas'] = stats.get('baldosas', 0) + 1
            if hit:
                stats['aciertos_baldosa'] = stats.get('aciertos_baldosa', 0) + 1
            else:
                stats['fallos_baldosa'] = stats.get('fallos_baldosa', 0) + 1
        return baldosa, hit

    # -- descenso con culling -------------------------------------------
    def _op_que_cubre(self, lx0, ly0, lx1, ly1):
        """Última op que cubre toda la ventana local sin ser tapada.

        Devuelve `('nada', None)`, `('rect', color)`, `('hijo', patron)` o
        `('parcial', None)` si la última op que toca la ventana no la cubre.
        """
        elegido = None
        for op in self.ops:
            toca = not (op[3] <= lx0 or op[1] >= lx1 or
                        op[4] <= ly0 or op[2] >= ly1)
            if not toca:
                continue
            cubre = (op[1] <= lx0 and lx1 <= op[3] and
                     op[2] <= ly0 and ly1 <= op[4])
            if not cubre:
                return ('parcial', None)
            if op[0] == 'rect':
                elegido = ('rect', op[5])
            else:
                elegido = ('hijo', op[5])
        if elegido is None:
            return ('nada', None)
        return elegido

    def descender_culling(self, M_dev, x0, y0, x1, y1, umbral=0.5,
                          max_nivel=64):
        """Desciende niveles cuyo hijo cubre toda la ventana (culling).

        Mientras la celda proyectada supere `umbral` y los cuatro vértices
        de la ventana caigan dentro de una misma celda y dentro de un rect
        de hijo sin que ninguna operación posterior los cubra, compone la
        matriz con la del hijo y baja un nivel sin tocar píxeles.  Devuelve
        `(patron, M_efectiva, niveles, medio)`; `medio` es True si al final
        la celda ya es menor que el umbral y basta el color medio.
        """
        import math
        pat = self
        M = tuple(float(v) for v in M_dev)
        niveles = 0
        puntos = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
        while niveles <= max_nivel:
            if tamano_proyectado(M, pat.xstep, pat.ystep) < umbral:
                return (pat, M, niveles, True)
            if niveles == max_nivel:
                break
            try:
                inv = invertir(M)
            except ZeroDivisionError:
                break
            locales = []
            celdas = set()
            xb0, yb0 = pat.bbox[0], pat.bbox[1]
            for (px, py) in puntos:
                xp, yp = aplicar(inv, px, py)
                celdas.add((math.floor((xp - xb0) / pat.xstep),
                            math.floor((yp - yb0) / pat.ystep)))
                locales.append((xp, yp))
            if len(celdas) != 1:
                break
            kx, ky = next(iter(celdas))
            lx0 = min(p[0] for p in locales) - kx * pat.xstep
            lx1 = max(p[0] for p in locales) - kx * pat.xstep
            ly0 = min(p[1] for p in locales) - ky * pat.ystep
            ly1 = max(p[1] for p in locales) - ky * pat.ystep
            # Si la ventana cae total o parcialmente fuera del BBox de la
            # celda no se puede descender por un hijo (el hueco es fondo).
            bx0, by0, bx1, by1 = pat.bbox
            if lx1 <= bx0 or lx0 >= bx1 or ly1 <= by0 or ly0 >= by1:
                break
            tipo, valor = pat._op_que_cubre(lx0, ly0, lx1, ly1)
            if tipo != 'hijo' or not isinstance(valor, PatronTeselado):
                break
            pat = valor
            M = componer(M, pat.matriz)
            niveles += 1
        return (pat, M, niveles,
                tamano_proyectado(M, pat.xstep, pat.ystep) < umbral)

    # -- rasterizado ----------------------------------------------------
    def _renderizar_puntos(self, W, H, M_dev, umbral, max_nivel, cache,
                           stats, muestras=1):
        out = [None] * (W * H)
        ss = max(1, int(muestras))
        total = ss * ss
        for y in range(H):
            for x in range(W):
                ac = [0, 0, 0]
                for sy in range(ss):
                    for sx in range(ss):
                        px = x + (sx + 0.5) / ss
                        py = y + (sy + 0.5) / ss
                        c = self.evaluar_punto(px, py, M_dev, umbral,
                                               max_nivel, cache, stats, 0)
                        ac[0] += c[0]
                        ac[1] += c[1]
                        ac[2] += c[2]
                out[y * W + x] = tuple(int(round(v / total)) for v in ac)
        return out

    def _renderizar_regiones(self, W, H, M_dev, umbral, max_nivel, cache,
                             stats):
        """Rasteriza por regiones: culling, sólidos y corte subpíxel.

        Mantiene una pila/recursión de rectángulos de índices de píxel.  Si
        la ventana cae en una sola celda y dentro de un rect sólido (o del
        fondo, sin ops que la toquen) se rellena de golpe.  Si cae en un
        hijo sin tapones posteriores se desciende un nivel.  Si el paso
        proyectado baja de `umbral` se rellena con `color_medio`.  En caso
        contrario se parte por la dimensión mayor hasta 1×1 px, donde se
        evalúa el centro con `evaluar_punto`; así el resultado coincide
        píxel a píxel con el evaluador puntual.
        """
        import math
        out = [None] * (W * H)
        if stats is None:
            stats = {}
        stats.setdefault('niveles', 0)
        stats.setdefault('medios', 0)

        def rellenar(ix0, iy0, ix1, iy1, col, campo):
            for yy in range(iy0, iy1):
                base = yy * W
                for xx in range(ix0, ix1):
                    out[base + xx] = col
            stats[campo] = stats.get(campo, 0) + 1
            stats['regiones'] = stats.get('regiones', 0) + 1

        def pintar(pat, M, ix0, iy0, ix1, iy1, nivel):
            if ix0 >= ix1 or iy0 >= iy1:
                return
            if nivel > max_nivel:
                col = pat.color_medio(cache)
                rellenar(ix0, iy0, ix1, iy1, col, 'limites')
                return
            if tamano_proyectado(M, pat.xstep, pat.ystep) < umbral:
                col = pat.color_medio(cache)
                stats['medios'] = stats.get('medios', 0) + 1
                rellenar(ix0, iy0, ix1, iy1, col, 'medios_reg')
                return
            if stats.get('niveles', 0) < min(nivel + 1, max_nivel):
                stats['niveles'] = min(nivel + 1, max_nivel)
            try:
                inv = invertir(M)
            except ZeroDivisionError:
                col = pat.color_medio(cache)
                rellenar(ix0, iy0, ix1, iy1, col, 'singular')
                return
            x0, y0, x1, y1 = float(ix0), float(iy0), float(ix1), float(iy1)
            esquinas = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
            bx0, by0, bx1, by1 = pat.bbox
            celdas = set()
            locales = []
            for (px, py) in esquinas:
                xp, yp = aplicar(inv, px, py)
                celdas.add((math.floor((xp - bx0) / pat.xstep),
                            math.floor((yp - by0) / pat.ystep)))
                locales.append((xp, yp))
            if len(celdas) == 1:
                kx, ky = next(iter(celdas))
                lx0 = min(p[0] for p in locales) - kx * pat.xstep
                lx1 = max(p[0] for p in locales) - kx * pat.xstep
                ly0 = min(p[1] for p in locales) - ky * pat.ystep
                ly1 = max(p[1] for p in locales) - ky * pat.ystep
                # Fuera del BBox de la celda: todo es fondo si la ventana
                # transformada queda completamente fuera (los cuatro lados).
                if (lx1 <= bx0 or lx0 >= bx1 or ly1 <= by0 or
                        ly0 >= by1):
                    rellenar(ix0, iy0, ix1, iy1, pat.fondo, 'solidos')
                    return
                dentro = (lx0 >= bx0 and lx1 <= bx1 and
                          ly0 >= by0 and ly1 <= by1)
                if dentro:
                    tipo, valor = pat._op_que_cubre(lx0, ly0, lx1, ly1)
                    if tipo == 'nada':
                        rellenar(ix0, iy0, ix1, iy1, pat.fondo,
                                 'solidos')
                        return
                    if tipo == 'rect':
                        rellenar(ix0, iy0, ix1, iy1, valor, 'solidos')
                        return
                    if tipo == 'hijo' and isinstance(valor, PatronTeselado):
                        M2 = componer(M, valor.matriz)
                        pintar(valor, M2, ix0, iy0, ix1, iy1, nivel + 1)
                        return
            if ix1 - ix0 <= 1 and iy1 - iy0 <= 1:
                px = (ix0 + ix1) * 0.5
                py = (iy0 + iy1) * 0.5
                col = pat.evaluar_punto(px, py, M, umbral, max_nivel,
                                        cache, stats, nivel)
                out[iy0 * W + ix0] = col
                stats['puntos'] = stats.get('puntos', 0) + 1
                return
            if (ix1 - ix0) >= (iy1 - iy0):
                mid = (ix0 + ix1) // 2
                if mid == ix0:
                    mid = ix0 + 1
                pintar(pat, M, ix0, iy0, mid, iy1, nivel)
                pintar(pat, M, mid, iy0, ix1, iy1, nivel)
            else:
                mid = (iy0 + iy1) // 2
                if mid == iy0:
                    mid = iy0 + 1
                pintar(pat, M, ix0, iy0, ix1, mid, nivel)
                pintar(pat, M, ix0, mid, ix1, iy1, nivel)

        pintar(self, tuple(float(v) for v in M_dev), 0, 0, W, H, 0)
        return out

    def renderizar_regiones(self, W, H, M_pagina=None, umbral=0.5,
                            max_nivel=64, fondo=(255, 255, 255),
                            cache_baldosas=None):
        """Atajo de rasterizado por regiones (sin baldosa axis-aligned)."""
        if M_pagina is None:
            M_pagina = identidad()
        M_dev = componer(M_pagina, self.matriz)
        stats = {'niveles': 0, 'medios': 0}
        cache = {}
        out = self._renderizar_regiones(W, H, M_dev, umbral, max_nivel,
                                        cache, stats)
        return out, stats

    def renderizar(self, W, H, M_pagina=None, umbral=0.5, muestras=1,
                   max_nivel=64, fondo=(255, 255, 255),
                   cache_baldosas=None, usar_baldosas=True,
                   usar_culling=True):
        """Rasteriza W x H con M_pagina que mapea dispositivo->dispositivo.

        `M_pagina` es la CTM de página en unidades de píxel (identidad por
        defecto; escala 1 px = 1 unidad).  `muestras` es el número de
        submuestras por eje (1, 2 o 4).  Con `muestras=1`:
          - si la transformación es axis-aligned y los periodos son enteros,
            se rasteriza una baldosa con `CacheBaldosas` y se copia por
            módulo (aciertos en `stats['aciertos_baldosa']`);
          - si no, se usa el descenso por regiones (`_renderizar_regiones`),
            que culla hijos y rellena sólidos y medias subpíxel.
        Devuelve `(lista_rgb, stats)` con W*H tuplas RGB.
        """
        if M_pagina is None:
            M_pagina = identidad()
        M_dev = componer(M_pagina, self.matriz)
        cache = {}
        stats = {'niveles': 0, 'medios': 0}
        ss = max(1, int(muestras))
        if ss == 1:
            if usar_baldosas:
                per = self.periodo_axis(M_dev)
                usa_tile = False
                if per is not None:
                    tw, th = per
                    # No rasterizar una baldosa gigantesca sólo para una
                    # ventana minúscula: en ese caso el descenso por regiones
                    # es más barato (y equivale píxel a píxel).
                    if (tw * th <= max(4096, 8 * W * H) and
                            tw <= max(128, 4 * W) and th <= max(128, 4 * H)):
                        usa_tile = True
                if usa_tile:
                    baldosa, _hit = self.rasterizar_baldosa(
                        M_dev, umbral=umbral, max_nivel=max_nivel, muestras=1,
                        cache_baldosas=cache_baldosas, stats=stats)
                    if baldosa is not None:
                        out = [None] * (W * H)
                        baldosa.copiar_a(out, W, 0, 0, W, H)
                        return out, stats
            if usar_culling:
                out = self._renderizar_regiones(
                    W, H, M_dev, umbral, max_nivel, cache, stats)
                return out, stats
        return self._renderizar_puntos(
            W, H, M_dev, umbral, max_nivel, cache, stats, muestras=ss), stats


def patron_teselado_sintetico(niveles=3, variantes=True, escala0=0.6):
    """Construye una cadena de `niveles` patrones teselados por nivel.

    Cada nivel k tiene dos variantes (A/B) con BBox (0,0,100,100), XStep e
    YStep 100, dos mitades rellenas con los patrones del nivel siguiente,
    cuatro rectángulos de torre y un marco de 3 unidades.  Las variantes se
    giran 17 y -29 grados y escalan 0.1 (nivel 0: escala `escala0`).  El
    último nivel pinta las mitades de blanco y negro.
    """
    import random
    rnd = random.Random(12345 + niveles)
    sig = None
    por_nivel = []
    for k in range(niveles - 1, -1, -1):
        nivel = []
        for v in range(2 if variantes else 1):
            if k == 0:
                m = escalar(escala0)
            else:
                m = componer(escalar(0.1), rotar(17 if v == 0 else -29))
            p = PatronTeselado(1000 + k * 10 + v, (0, 0, 100, 100), 100, 100,
                               matriz=m)
            if sig is None:
                p.rect(0, 0, 50, 100, (255, 255, 255))
                p.rect(50, 0, 100, 100, (0, 0, 0))
            else:
                p.hijo(0, 0, 50, 100, sig[0])
                p.hijo(50, 0, 100, 100, sig[1 % len(sig)])
            col_torre = (rnd.randrange(20, 230), rnd.randrange(20, 230),
                         rnd.randrange(20, 230))
            for j in range(4):
                p.rect(20 + j * 15, 30, 32 + j * 15, 70, col_torre)
            col_marco = (rnd.randrange(20, 230), rnd.randrange(20, 230),
                         rnd.randrange(20, 230))
            p.marco(0, 0, 100, 100, 3, col_marco)
            nivel.append(p)
        sig = nivel
        por_nivel.append(nivel)
    return por_nivel[0][0], por_nivel
