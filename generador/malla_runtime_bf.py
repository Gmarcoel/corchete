"""Aritmética Q16.16 en 8 nibbles para el runtime BF de mallas.

Cada número ocupa 8 celdas consecutivas con valores 0..15 (nibbles base 16,
little-endian) que forman un entero de 32 bits en complemento a dos con 16
bits fraccionarios.  Las operaciones copian sus operandos a un bloque local
junto a los temporales (para que los macros de BF no recorran grandes
distancias de cinta en sus bucles) y trabajan allí.
"""

import sombreado as _som


def cpb(b, src, dst, tmp):
    """copia segura: limpia tmp antes de b.copy (que exige tmp=0)."""
    b.clear(tmp)
    b.copy(src, dst, tmp)


class _Corredor:
    def __init__(self, pasillo):
        self.pasillo = int(pasillo)


class Aritmetica32:
    def __init__(self, b, pasillo, work_base, work_cells, tabla_base=None):
        self.b = b
        self.M = _Corredor(pasillo)
        self.work = [int(work_base) + i for i in range(int(work_cells))]
        self._sp = 0
        self.aux = int(work_base) - 2
        self.aux2 = int(work_base) - 3
        self.c4 = int(work_base) - 4
        self.c8 = int(work_base) - 5
        self.c16 = int(work_base) - 6
        self.aux3 = int(work_base) - 7
        self.aux4 = int(work_base) - 8
        self.aux5 = int(work_base) - 9
        self.idx_slot = int(pasillo) - 12
        self.out_slot = int(pasillo) - 11
        self.val_slot = int(pasillo) - 10
        self.tmp_slot = int(pasillo) - 9
        for c in (self.aux, self.aux2, self.aux3, self.aux4, self.aux5,
                  self.idx_slot, self.out_slot, self.val_slot, self.tmp_slot):
            b.clear(c)
        b.set(self.c4, 4); b.set(self.c8, 8); b.set(self.c16, 16)
        self.tabla_lo = tabla_base
        self.tabla_hi = None if tabla_base is None else int(tabla_base) + 256
        self._tabla_lista = False

    # -- pila de temporales ------------------------------------------------
    def reservar(self, n):
        if self._sp + n > len(self.work):
            raise RuntimeError('temporales de Aritmetica32 agotados')
        w = self.work[self._sp:self._sp + n]
        self._sp += n
        for c in w:
            self.b.clear(c)
        return _Res(self, w)

    # -- copia local / salida ---------------------------------------------
    def _load(self, src, dst):
        b = self.b
        for i in range(8):
            b.clear(dst + i)
            cpb(b, src + i, dst + i, self.aux)

    def _store(self, src, dst):
        b = self.b
        for i in range(8):
            b.clear(dst + i)
            cpb(b, src + i, dst + i, self.aux2)

    def clear(self, addr):
        b = self.b
        for i in range(8):
            b.clear(addr + i)

    def copy(self, src, dst):
        self._store(src, dst)

    def set_real(self, addr, valor):
        b = self.b
        v = int(round(float(valor) * 65536.0)) & 0xFFFFFFFF
        for i in range(8):
            b.set(addr + i, (v >> (4 * i)) & 15)

    def set_int(self, addr, valor):
        self.set_real(addr, float(int(valor)))

    def _idx_get(self, base, idx_cell, out):
        b = self.b
        b.clear(self.idx_slot)
        cpb(b, idx_cell, self.idx_slot, self.aux)
        _som.idx_get(b, self.M, base, self.idx_slot, self.out_slot,
                     self.tmp_slot)
        b.clear(out)
        cpb(b, self.out_slot, out, self.aux)

    def _idx_set(self, base, idx_cell, val_cell):
        b = self.b
        b.clear(self.idx_slot)
        cpb(b, idx_cell, self.idx_slot, self.aux)
        b.clear(self.val_slot)
        cpb(b, val_cell, self.val_slot, self.aux2)
        _som.idx_set(b, self.M, base, self.idx_slot, self.val_slot,
                     self.tmp_slot)

    def setc(self, cell, valor):
        """Fija una celda a un entero usando un temporal cercano (cualquier valor)."""
        b = self.b
        val = int(valor)
        b.clear(cell)
        if val <= 20:
            if val:
                b.add(cell, val)
            return
        tmp = getattr(self, '_tset', None)
        if tmp is None:
            tmp = int(self._fis_free_cell()) if hasattr(self, '_fis_free_cell') else cell + 1
        digits = str(val)
        b.add(cell, int(digits[0]))
        for ch in digits[1:]:
            d = int(ch)
            b.at(cell); b.emit('['); b.emit('-')
            b.at(tmp); b.emit('+' * 10)
            b.at(cell); b.emit(']')
            b.at(tmp); b.emit('['); b.emit('-')
            b.at(cell); b.emit('+')
            b.at(tmp); b.emit(']')
            if d:
                b.add(cell, d)

    # -- booleanos locales (sin usar SCRATCH lejano) ---------------------
    def _not01(self, a, out):
        b = self.b
        b.clear(out); b.set(out, 1)
        b.clear(self.aux)
        cpb(b, a, self.aux, self.aux2)
        b.if_(self.aux, lambda: b.clear(out))

    def _and01(self, a, c, out):
        b = self.b
        b.clear(out); b.clear(self.aux4)
        cpb(b, c, self.aux4, self.aux2)
        def si():
            b.clear(out); cpb(b, a, out, self.aux2)
        b.if_(self.aux4, si)

    def _or01(self, a, c, out):
        b = self.b
        b.clear(out); b.clear(self.aux4)
        cpb(b, a, self.aux4, self.aux2)
        def si():
            b.set(out, 1)
        b.if_(self.aux4, si)
        b.clear(self.aux4)
        cpb(b, c, self.aux4, self.aux2)
        b.if_(self.aux4, si)

    def _if_zero(self, cond, body):
        self._not01(cond, self.aux3)
        self.b.if_(self.aux3, body)

    # -- comparaciones básicas sobre celdas locales ----------------------
    def _lt_unsigned_local(self, x, y, out, w):
        """x,y locales; out=1 si x<y (sin signo)."""
        b = self.b
        res, done, lt, gt, a, u, v, scr, flag, tmp, fd = w
        b.clear(res); b.clear(done)
        for i in range(7, -1, -1):
            b.clear(fd); cpb(b, done, fd, tmp)
            def paso(i=i, fd=fd):
                b.clear(lt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr)
                b.lt(x + i, y + i, lt, a, u, v, scratch=scr)
                b.clear(gt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr)
                b.lt(y + i, x + i, gt, a, u, v, scratch=scr)
                b.clear(flag); cpb(b, gt, flag, tmp)
                def si_gt():
                    b.set(done, 1)
                b.if_(flag, si_gt)
                b.clear(flag); cpb(b, lt, flag, tmp)
                def si_lt():
                    b.set(res, 1); b.set(done, 1)
                b.if_(flag, si_lt)
            b.clear(tmp)
            self._if_zero(fd, paso)
        b.clear(out); cpb(b, res, out, self.aux)

    def is_neg(self, src, out):
        b = self.b
        with self.reservar(14) as w:
            lx = w[0]
            self._load(src, lx)
            lt, u, v, tmp, scr = w[8], w[9], w[10], w[11], w[12]
            b.clear(lt); b.clear(u); b.clear(v); b.clear(tmp); b.clear(scr)
            b.lt(lx + 7, self.c8, lt, u, v, tmp, scratch=scr)
            b.clear(out)
            self._not01(lt, out)

    def is_zero(self, src, out):
        b = self.b
        with self.reservar(12) as w:
            lx = w[0]
            self._load(src, lx)
            flag, tmp = w[8], w[9]
            b.clear(out); b.set(out, 1)
            for i in range(8):
                b.clear(flag); cpb(b, lx + i, flag, tmp)
                b.if_(flag, lambda: b.clear(out))

    def _lt_signed_local(self, x, y, out, w):
        """x,y locales; out=1 si x<y con signo. w: 20 celdas."""
        b = self.b
        nx, ny, res, diff, flag, tmp, u, v, a, scr = w[:10]
        # signos: negativo si nibble7 >= 8
        b.clear(u); b.clear(v); b.clear(tmp); b.clear(scr)
        b.lt(x + 7, self.c8, flag, u, v, tmp, scratch=scr)
        self._not01(flag, nx)
        b.clear(u); b.clear(v); b.clear(tmp); b.clear(scr)
        b.lt(y + 7, self.c8, flag, u, v, tmp, scratch=scr)
        self._not01(flag, ny)
        # comparación sin signo
        with self.reservar(11) as w2:
            self._lt_unsigned_local(x, y, res, w2)
        # signos distintos -> manda nx; iguales -> res
        self._not01(ny, u)
        self._and01(nx, u, flag)
        self._not01(nx, v)
        self._and01(v, ny, diff)
        self._or01(flag, diff, a)
        b.clear(out); cpb(b, res, out, self.aux)
        def dist():
            b.clear(out); cpb(b, nx, out, self.aux)
        b.if_(a, dist)

    def lt_signed(self, x, y, out):
        b = self.b
        with self.reservar(42) as w:
            lx = w[0]; ly = w[8]
            self._load(x, lx); self._load(y, ly)
            self._lt_signed_local(lx, ly, out, w[16:26])

    # -- suma, resta, negación -------------------------------------------
    def _add_nib_local(self, x, y, cin, out, cout, w):
        b = self.b
        t, lt, tmp, a, u, v, scr, f = w[:8]
        b.clear(t); b.clear(lt); b.clear(tmp); b.clear(a)
        b.clear(u); b.clear(v); b.clear(scr); b.clear(f)
        cpb(b, x, t, tmp); cpb(b, y, t, tmp); cpb(b, cin, t, tmp)
        b.clear(tmp); b.clear(a); b.clear(u); b.clear(v); b.clear(scr)
        b.lt(t, self.c16, lt, a, u, v, scratch=scr)
        b.clear(out); cpb(b, t, out, tmp)
        b.clear(f); cpb(b, lt, f, tmp)
        b.clear(tmp)
        self._if_zero(f, lambda: b.sub(out, 16))
        self._not01(lt, cout)

    def add(self, x, y, dst):
        b = self.b
        with self.reservar(48) as w:
            lx, ly, lr = w[0], w[8], w[16]
            self._load(x, lx); self._load(y, ly)
            ww = w[24:32]
            cin, cout = w[32], w[33]
            b.clear(cin)
            for i in range(8):
                self._add_nib_local(lx + i, ly + i, cin, lr + i, cout, ww)
                b.clear(cin); cpb(b, cout, cin, self.aux2)
            self._store(lr, dst)

    def sub(self, x, y, dst):
        b = self.b
        with self.reservar(48) as w:
            lx, ly, lr = w[0], w[8], w[16]
            self._load(x, lx); self._load(y, ly)
            borrow, t, cnt, tmp, lt, a, u, v, scr, out, flag, aux = w[24:36]
            b.clear(borrow)
            for i in range(8):
                b.clear(t); b.add(t, 16); cpb(b, lx + i, t, tmp)
                b.clear(cnt); cpb(b, ly + i, cnt, tmp)
                def ry(cnt=cnt, t=t, tmp=tmp):
                    b.sub(t, 1); b.sub(cnt, 1)
                b.while_(cnt, ry)
                b.clear(cnt); cpb(b, borrow, cnt, tmp)
                def rb(cnt=cnt, t=t, tmp=tmp):
                    b.sub(t, 1); b.sub(cnt, 1)
                b.while_(cnt, rb)
                b.clear(lt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr)
                b.lt(t, self.c16, lt, a, u, v, scratch=scr)
                b.clear(out); cpb(b, t, out, tmp)
                b.clear(flag); cpb(b, lt, flag, tmp)
                b.clear(aux)
                self._if_zero(flag, lambda: b.sub(out, 16))
                b.clear(lr + i); cpb(b, out, lr + i, tmp)
                b.clear(borrow); cpb(b, lt, borrow, self.aux2)
            self._store(lr, dst)

    def _neg_local(self, src, dst, w):
        b = self.b
        t, cnt, tmp, carry, lt, a, u, v, scr = w[:9]
        for i in range(8):
            b.clear(t); b.add(t, 15)
            b.clear(cnt); cpb(b, src + i, cnt, tmp)
            def r(cnt=cnt, t=t, tmp=tmp):
                b.sub(t, 1); b.sub(cnt, 1)
            b.while_(cnt, r)
            b.clear(dst + i); cpb(b, t, dst + i, tmp)
        b.clear(carry); b.set(carry, 1)
        for i in range(8):
            b.clear(t); cpb(b, dst + i, t, tmp); cpb(b, carry, t, tmp)
            b.clear(lt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr)
            b.lt(t, self.c16, lt, a, u, v, scratch=scr)
            b.clear(dst + i); cpb(b, t, dst + i, tmp)
            b.clear(tmp)
            self._if_zero(lt, lambda i=i: b.sub(dst + i, 16))
            b.clear(carry); self._not01(lt, carry)

    def neg(self, src, dst):
        b = self.b
        with self.reservar(32) as w:
            lx, lr = w[0], w[8]
            self._load(src, lx)
            self._neg_local(lx, lr, w[16:32])
            self._store(lr, dst)

    # -- limitar -----------------------------------------------------------
    def limitar(self, x, lo, hi, dst):
        b = self.b
        with self.reservar(80) as w:
            lx, llo, lhi, lr = w[0], w[8], w[16], w[24]
            self._load(x, lx); self._load(lo, llo); self._load(hi, lhi)
            flo, fhi, u, v, tmp, a, scr = w[32:39]
            b.clear(flo); b.clear(fhi)
            self._lt_signed_local(lx, llo, flo, w[40:50])
            self._lt_signed_local(lhi, lx, fhi, w[50:60])
            self._load(lx, lr)
            b.clear(u); cpb(b, flo, u, tmp)
            b.if_(u, lambda: self._load(llo, lr))
            b.clear(v); cpb(b, fhi, v, tmp)
            b.if_(v, lambda: self._load(lhi, lr))
            self._store(lr, dst)

    # -- multiplicación por tabla -----------------------------------------
    def init_tabla(self):
        if self.tabla_lo is None or self._tabla_lista:
            return
        b = self.b
        for idx in range(256):
            a, c = divmod(idx, 16)
            v = a * c
            b.set(self.tabla_lo + idx, v & 15)
        for idx in range(256):
            a, c = divmod(idx, 16)
            v = a * c
            b.set(self.tabla_hi + idx, (v >> 4) & 15)
        self._tabla_lista = True

    def _mul_nib_local(self, a, c, lo, hi, w):
        b = self.b
        idx, tmp, flag, cnt, u, v, scr = w[:7]
        b.clear(idx)
        b.clear(cnt); cpb(b, a, cnt, tmp)
        def rep():
            b.add(idx, 16); b.sub(cnt, 1)
        b.while_(cnt, rep)
        b.clear(cnt); cpb(b, c, cnt, tmp)
        def rep2():
            b.add(idx, 1); b.sub(cnt, 1)
        b.while_(cnt, rep2)
        b.clear(u); b.clear(v)
        self._idx_get(self.tabla_lo, idx, u)
        self._idx_get(self.tabla_hi, idx, v)
        b.clear(lo); cpb(b, u, lo, tmp)
        b.clear(hi); cpb(b, v, hi, tmp)

    def _sumar_en_arreglo(self, arr, idx_cell, val, w):
        """arr[idx] += val (nibble) con acarreo base16, en arreglo de 16."""
        b = self.b
        p, carry, valc, cnt, old, t, lt, u, v, scr, tmp, flag = w[:12]
        b.clear(p); cpb(b, idx_cell, p, tmp)
        b.clear(carry)
        b.clear(valc); cpb(b, val, valc, tmp)
        b.clear(cnt); b.set(cnt, 16)
        sigue = w[12]
        b.clear(sigue); b.set(sigue, 1)
        def paso():
            b.clear(old); b.clear(u); b.clear(tmp)
            self._idx_get(arr, p, old)
            b.clear(t); cpb(b, old, t, tmp); cpb(b, valc, t, tmp)
            cpb(b, carry, t, tmp)
            b.clear(lt); b.clear(u); b.clear(v); b.clear(scr); b.clear(tmp); b.clear(flag)
            b.lt(t, self.c16, lt, u, v, scr, scratch=flag)
            # resultado = t (si <16) o t-16
            b.clear(flag); cpb(b, lt, flag, tmp)
            b.clear(tmp)
            self._if_zero(flag, lambda: b.sub(t, 16))
            self._idx_set(arr, p, t)
            # carry = !lt; valc = 1
            b.clear(carry); self._not01(lt, carry)
            b.clear(valc)
            b.add(p, 1)
            b.sub(cnt, 1)
            # seguir si carry!=0 y cnt!=0
            b.clear(sigue); b.clear(flag); cpb(b, carry, flag, tmp)
            def hay_carry():
                b.clear(u); cpb(b, cnt, u, tmp)
                def hay_cnt():
                    b.set(sigue, 1)
                b.if_(u, hay_cnt)
            b.if_(flag, hay_carry)
        b.while_(sigue, paso)

    def mul(self, x, y, dst):
        b = self.b
        self.init_tabla()
        with self.reservar(180) as w:
            lx = w[0]; ly = w[8]; prod = w[16]; lr = w[32]
            sc = w[40]
            self._load(x, lx); self._load(y, ly)
            # signos
            sx, sy, tmp = sc, sc + 1, sc + 2
            u, v, flag, scr = sc + 3, sc + 4, sc + 5, sc + 6
            self._copy_local = None
            # is_neg local
            b.clear(u); b.clear(v); b.clear(tmp); b.clear(scr)
            b.lt(lx + 7, self.c8, flag, u, v, tmp, scratch=scr)
            self._not01(flag, sx)
            b.clear(u); b.clear(v); b.clear(tmp); b.clear(scr)
            b.lt(ly + 7, self.c8, flag, u, v, tmp, scratch=scr)
            self._not01(flag, sy)
            # magnitudes
            magx, magy, negtmp = sc + 10, sc + 20, sc + 7
            self._load(lx, magx)
            b.clear(negtmp); cpb(b, sx, negtmp, tmp)
            def ngx():
                self._neg_local(magx, magx, [sc + 40 + i for i in range(9)])
            b.if_(negtmp, ngx)
            self._load(ly, magy)
            b.clear(negtmp); cpb(b, sy, negtmp, tmp)
            def ngy():
                self._neg_local(magy, magy, [sc + 50 + i for i in range(9)])
            b.if_(negtmp, ngy)
            for i in range(16):
                b.clear(prod + i)
            wm = [sc + 60 + i for i in range(7)]
            ws = [sc + 70 + i for i in range(13)]
            i_idx, j_idx, ci, cj, aval, bval, lo, hi, pos = [sc + 90 + i for i in range(9)]
            b.clear(i_idx); b.clear(ci); b.set(ci, 8)
            def bucle_i():
                b.clear(j_idx); b.clear(cj); b.set(cj, 8)
                self._idx_get(magx, i_idx, aval)
                def bucle_j():
                    self._idx_get(magy, j_idx, bval)
                    self._mul_nib_local(aval, bval, lo, hi, wm)
                    b.clear(pos); cpb(b, i_idx, pos, tmp)
                    sc32 = sc + 99
                    b.clear(sc32); cpb(b, j_idx, sc32, tmp)
                    def suma_pos():
                        b.add(pos, 1); b.sub(sc32, 1)
                    b.while_(sc32, suma_pos)
                    self._sumar_en_arreglo(prod, pos, lo, ws)
                    b.add(pos, 1)
                    self._sumar_en_arreglo(prod, pos, hi, ws)
                    b.add(j_idx, 1); b.sub(cj, 1)
                b.while_(cj, bucle_j)
                b.add(i_idx, 1); b.sub(ci, 1)
            b.while_(ci, bucle_i)
            for k in range(8):
                b.clear(lr + k); cpb(b, prod + k + 4, lr + k, tmp)
            # signo = sx xor sy
            c40,c41,c42,c43,c44 = sc+40,sc+41,sc+42,sc+43,sc+44
            self._not01(sy, c40)
            self._and01(sx, c40, c41)
            self._not01(sx, c42)
            self._and01(c42, sy, c43)
            self._or01(c41, c43, c44)
            def ng():
                self._neg_local(lr, lr, [sc + 40 + i for i in range(9)])
            b.if_(c44, ng)
            self._store(lr, dst)

    # -- división larga base 16 -------------------------------------------
    def _cmp_local(self, x, y, out, w):
        """out=1 si x (9 nibbles) >= y (8 nibbles). w: 10 celdas."""
        b = self.b
        res, done, flag, tmp, a, u, v, scr, lt, gt = w[:10]
        b.clear(res); b.clear(done)
        b.clear(flag); cpb(b, x + 8, flag, tmp)
        def r8():
            b.set(res, 1); b.set(done, 1)
        b.if_(flag, r8)
        for i in range(7, -1, -1):
            b.clear(a); cpb(b, done, a, tmp)
            def paso(i=i):
                b.clear(lt); b.clear(u); b.clear(v); b.clear(scr); b.clear(tmp)
                b.lt(x + i, y + i, lt, u, v, scr, scratch=tmp)
                b.clear(gt); b.clear(u); b.clear(v); b.clear(scr); b.clear(tmp)
                b.lt(y + i, x + i, gt, u, v, scr, scratch=tmp)
                b.clear(flag); cpb(b, gt, flag, tmp)
                def si_gt():
                    b.set(res, 1); b.set(done, 1)
                b.if_(flag, si_gt)
                b.clear(flag); cpb(b, lt, flag, tmp)
                def si_lt():
                    b.set(done, 1)
                b.if_(flag, si_lt)
            b.clear(tmp)
            self._if_zero(a, paso)
        # si todos los nibbles eran iguales (done==0), rem>=ay
        self._not01(done, flag)
        def iguales():
            b.set(res, 1)
        b.if_(flag, iguales)
        b.clear(out); cpb(b, res, out, self.aux)

    def _restar_local(self, rem, ay, w):
        b = self.b
        borrow, t, cnt, tmp, lt, a, u, v, scr, flag = w[:10]
        b.clear(borrow)
        for i in range(9):
            b.clear(t); b.add(t, 16); cpb(b, rem + i, t, tmp)
            if i < 8:
                b.clear(cnt); cpb(b, ay + i, cnt, tmp)
                def r(cnt=cnt, t=t, tmp=tmp):
                    b.sub(t, 1); b.sub(cnt, 1)
                b.while_(cnt, r)
            b.clear(cnt); cpb(b, borrow, cnt, tmp)
            def rb(cnt=cnt, t=t, tmp=tmp):
                b.sub(t, 1); b.sub(cnt, 1)
            b.while_(cnt, rb)
            b.clear(lt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr)
            b.lt(t, self.c16, lt, a, u, v, scratch=tmp)
            b.clear(rem + i); cpb(b, t, rem + i, tmp)
            b.clear(flag); cpb(b, lt, flag, tmp)
            b.clear(tmp)
            self._if_zero(flag, lambda i=i: b.sub(rem + i, 16))
            b.clear(borrow); cpb(b, lt, borrow, self.aux2)

    def div(self, x, y, dst):
        b = self.b
        with self.reservar(170) as w:
            lx = w[0]; ly = w[8]; lr = w[16]
            self._load(x, lx); self._load(y, ly)
            sc = w[24]
            # signos y zero
            sx, sy, zero, tmp, flag, u, v, scr = [sc + i for i in range(8)]
            b.clear(u); b.clear(v); b.clear(tmp); b.clear(scr)
            b.lt(lx + 7, self.c8, flag, u, v, tmp, scratch=scr)
            self._not01(flag, sx)
            b.clear(u); b.clear(v); b.clear(tmp); b.clear(scr)
            b.lt(ly + 7, self.c8, flag, u, v, tmp, scratch=scr)
            self._not01(flag, sy)
            b.clear(zero); b.set(zero, 1)
            for i in range(8):
                b.clear(flag); cpb(b, ly + i, flag, tmp)
                b.if_(flag, lambda: b.clear(zero))
            magx = sc + 10; magy = sc + 20
            self._load(lx, magx)
            b.clear(flag); cpb(b, sx, flag, tmp)
            b.if_(flag, lambda: self._neg_local(magx, magx, [sc + 60 + i for i in range(9)]))
            self._load(ly, magy)
            b.clear(flag); cpb(b, sy, flag, tmp)
            b.if_(flag, lambda: self._neg_local(magy, magy, [sc + 70 + i for i in range(9)]))
            q = sc + 30; rem = sc + 42
            for i in range(12): b.clear(q + i)
            for i in range(9): b.clear(rem + i)
            pos, cnt, qd, sigue, ni, tmp2 = [sc + 51 + i for i in range(6)]
            wcmp = [sc + 60 + i for i in range(10)]
            wrest = [sc + 70 + i for i in range(10)]
            auxs = [sc + 80 + i for i in range(12)]
            b.clear(cnt); b.set(cnt, 12)
            b.clear(pos); b.set(pos, 12)
            def iter_pos():
                b.sub(pos, 1)
                b.clear(rem + 8); cpb(b, rem + 7, rem + 8, tmp)
                for k in range(7, 0, -1):
                    b.clear(rem + k); cpb(b, rem + k - 1, rem + k, tmp)
                b.clear(rem)
                b.clear(auxs[0]); b.clear(auxs[1]); b.clear(auxs[2]); b.clear(auxs[3])
                b.lt(pos, self.c4, auxs[0], auxs[1], auxs[2], auxs[3], scratch=auxs[4])
                b.clear(tmp2); cpb(b, auxs[0], tmp2, tmp)
                def trae_ax():
                    b.clear(ni); cpb(b, pos, ni, tmp)
                    b.clear(auxs[4]); b.set(auxs[4], 4)
                    b.clear(auxs[5]); cpb(b, auxs[4], auxs[5], tmp)
                    def r4(ni=ni, tmp=tmp):
                        b.sub(ni, 1); b.sub(auxs[5], 1)
                    b.while_(auxs[5], r4)
                    b.clear(auxs[6])
                    self._idx_get(magx, ni, auxs[6])
                    b.clear(rem); cpb(b, auxs[6], rem, tmp)
                b.clear(tmp)
                self._if_zero(tmp2, trae_ax)
                b.clear(qd)
                b.clear(sigue); b.set(sigue, 1)
                def loop_q():
                    self._cmp_local(rem, magy, auxs[7], wcmp)
                    b.clear(flag); cpb(b, auxs[7], flag, tmp)
                    b.clear(sigue)
                    def ge():
                        b.add(qd, 1)
                        self._restar_local(rem, magy, wrest)
                        b.set(sigue, 1)
                    b.if_(flag, ge)
                b.while_(sigue, loop_q)
                self._idx_set(q, pos, qd)
            b.while_(cnt, lambda: (iter_pos(), b.sub(cnt, 1)))
            for k in range(8):
                b.clear(lr + k); cpb(b, q + k, lr + k, tmp)
            # signo
            c40,c41,c42,c43,c44 = sc+92,sc+93,sc+94,sc+95,sc+96
            self._not01(sy, c40)
            self._and01(sx, c40, c41)
            self._not01(sx, c42)
            self._and01(c42, sy, c43)
            self._or01(c41, c43, c44)
            b.if_(c44, lambda: self._neg_local(lr, lr, [sc + 100 + i for i in range(9)]))
            self._store(lr, dst)
            b.clear(flag); cpb(b, zero, flag, tmp)
            b.if_(flag, lambda: self.clear(dst))


class _Res:
    def __init__(self, arit, w):
        self.arit = arit
        self.w = w

    def __enter__(self):
        return self.w

    def __exit__(self, *exc):
        b = self.arit.b
        for c in self.w:
            b.clear(c)
        self.arit._sp -= len(self.w)
        return False


# ===========================================================================
# Runtime de sombreados de malla (tipos 4-7) sobre celdas de cinta
# ===========================================================================
# Bloque lineal propio dentro del hueco 115000..120800 (sin solapar con
# PARSER_EXTRA 114000..114128 ni OCG 141900..142100).  La geometría y el
# framebuffer RGBA se guardan en la cola libre de PDF_BASE (arena paso 2):
# cada celda lógica de arena ocupa dos celdas físicas y sólo se usan las
# direcciones [PDF_BASE+offset, PDF_BASE+offset+cap) si LENPDF queda por
# debajo.  La disposición es fija para que las direcciones de los operandos
# sean constantes en el BF emitido.

MALLA_LINEAL_LO = 30_500_000
MALLA_LINEAL_HI = 30_506_600
_SHIFT_MALLA = MALLA_LINEAL_LO - 114_200
MALLA_NUM_BASE = 115_491 + _SHIFT_MALLA
MALLA_WORK_BASE = 115_500 + _SHIFT_MALLA
MALLA_WORK_CELLS = 180
MALLA_SCALAR_BASE = 115_720 + _SHIFT_MALLA  # escalares cerca del trabajo (tabla/corredor arriba)
MALLA_TABLA_BASE = 116_300 + _SHIFT_MALLA
MALLA_PASILLO = 116_900 + _SHIFT_MALLA
MALLA_SCALAR_FIN = 116_300 + _SHIFT_MALLA
MALLA_ARENA_BASE = 50_000_000
MALLA_ARENA_HI = MALLA_ARENA_BASE + 5_780_000
# Cola de PDF_BASE reservada para el runtime de mallas (índices desde
# PDF_BASE; el PDF debe terminar antes de MALLA_PDF_AUX_OFF).
MALLA_PDF_AUX_OFF = 1_120_000
MALLA_PDF_AUX_CAP = 60_000
MALLA_PDF_GEOM_OFF = 1_180_000
MALLA_PDF_GEOM_CAP = 600_000
MALLA_PDF_FB_OFF = 1_780_000
MALLA_PDF_FB_CAP = 4_000_000
MALLA_VSTRIDE = 22          # x(7) + y(7) + 4 colores * 2 nibbles
MALLA_TSTRIDE = 3 * MALLA_VSTRIDE
MALLA_MAX_TRIS = 9000


class MallaRuntimeBF:
    """Emisor del parser/decodificador/rasterizador BF de mallas 4-7."""

    def __init__(self, b, leer_byte_cb=None):
        self.PREVC_CBASE = MALLA_PDF_AUX_OFF + 100
        self.NEWC_CBASE = MALLA_PDF_AUX_OFF + 200
        self.NODE_BASE = MALLA_PDF_AUX_OFF + 1000
        self.b = b
        self.leer_byte_cb = leer_byte_cb
        self.f = Aritmetica32(b, MALLA_PASILLO, MALLA_WORK_BASE,
                              MALLA_WORK_CELLS, tabla_base=MALLA_TABLA_BASE)
        self._np_low = MALLA_NUM_BASE
        self._np_high = 115_680 + _SHIFT_MALLA
        self._np_turn = 0
        self._sp = MALLA_SCALAR_BASE
        self.N = {}
        self.S = {}
        self.A = {}
        self._layout()

    def num(self, nombre, n=1):
        if n == 1:
            # Los numeros se colocan primero pegados al bloque de trabajo
            # (zona baja, descendiendo) para que las copias BF entre
            # operandos sean cortas; si se agota, se usa la zona alta.
            if self._np_low - 8 >= MALLA_LINEAL_LO:
                a = self._np_low - 8
                self._np_low = a
            else:
                a = self._np_high
                assert a + 8 <= MALLA_TABLA_BASE - 8, (nombre, a)
                self._np_high = a + 8
            self.N[nombre] = a
            return a
        arr = []
        for i in range(n):
            arr.append(self.num('%s_%d' % (nombre, i)))
        self.N[nombre] = arr
        return arr

    def cel(self, nombre, n=1):
        if n == 1:
            a = self._sp
            assert a + 1 <= MALLA_SCALAR_FIN - 8, (nombre, a)
            self._sp += 1
            self.S[nombre] = a
            return a
        arr = []
        for i in range(n):
            arr.append(self.cel('%s_%d' % (nombre, i)))
        self.S[nombre] = arr
        return arr

    def arr(self, nombre, n):
        a = self._sp
        assert a + n <= MALLA_SCALAR_FIN - 8, (nombre, a, n)
        self._sp += n
        self.A[nombre] = a
        return a

    # -- disposición fija de estado ---------------------------------------
    def _layout(self):
        N = self.allocate = self.num
        # Números calientes primero (quedan más cerca del bloque de trabajo).
        self.T1 = self.num('T1'); self.T2 = self.num('T2'); self.T3 = self.num('T3')
        self.T4 = self.num('T4'); self.T5 = self.num('T5'); self.T6 = self.num('T6')
        self.C_ZERO = self.num('C_ZERO')
        self.C_HALF = self.num('C_HALF')
        self.C_ONE = self.num('C_ONE')
        self.C_255 = self.num('C_255')
        self.C_2047 = self.num('C_2047')
        self.C_M2047 = self.num('C_M2047')
        self.C_TEN = self.num('C_TEN')
        self.C_01 = self.num('C_01')
        self.C_Q25 = self.num('C_Q25')
        self.C_Q125 = self.num('C_Q125')
        self.C_Q75 = self.num('C_Q75')
        self.C_2 = self.num('C_2')
        self.C_100 = self.num('C_100')
        self.RAW = self.num('RAW'); self.U = self.num('U'); self.V = self.num('V')
        self.VX = self.num('VX'); self.VY = self.num('VY')
        self.AX = self.num('AX'); self.BX = self.num('BX'); self.CX = self.num('CX')
        self.AY = self.num('AY'); self.BY = self.num('BY'); self.CY = self.num('CY')
        self.CA = self.num('CA', 4); self.CB = self.num('CB', 4)
        self.MAXC = self.num('MAXC'); self.MAXK = self.num('MAXK')
        self.XV = self.num('XV', 3); self.YV = self.num('YV', 3)
        self.CV = [self.num('CV%d' % v, 4) for v in range(3)]
        self.AREA = self.num('AREA'); self.INVA = self.num('INVA')
        self.WV = self.num('WV', 3); self.CW = self.num('CW', 3)
        self.RW = self.num('RW', 3)
        self.EX = self.num('EX', 3); self.EY = self.num('EY', 3)
        self.GX = self.num('GX', 4); self.GY = self.num('GY', 4)
        self.RCOL = self.num('RCOL', 4); self.COL = self.num('COL', 4)
        self.PFX = self.num('PFX'); self.PFY = self.num('PFY')
        self.PTX = self.num('PTX'); self.PTY = self.num('PTY')
        self.PG = self.num('PG', 6)
        self.SH = self.num('SH', 6)
        self.CMB = self.num('CMB', 6)
        self.DEC = self.num('DEC', 12)
        self.BBOX = self.num('BBOX', 4)
        self.P_TMP = self.num('P_TMP'); self.P_TMP2 = self.num('P_TMP2')
        self.P_DIG = self.num('P_DIG'); self.P_FACTOR = self.num('P_FACTOR')
        self.INV_MAXC = self.num('INV_MAXC'); self.INV_MAXK = self.num('INV_MAXK')
        self.CVAL = self.num('CVAL')
        self.STEP = self.num('STEP')
        # Esquinas persistentes del parche (tipo 6/7): x,y y 4 componentes.
        self.PXN = self.num('PXN', 4)
        self.PYN = self.num('PYN', 4)
        self.PCN = [[self.num('PCN%d_%d' % (j, c)) for c in range(4)]
                    for j in range(4)]
        # Escalares de estado y trabajo.
        self.SRC_CUR = self.cel('SRC_CUR')
        self.SRC_BITN = self.cel('SRC_BITN')
        self.SRC_EOF = self.cel('SRC_EOF')
        self.SRC_MODE = self.cel('SRC_MODE')
        self.SRC_POS = self.cel('SRC_POS')
        self.SRC_REM = self.cel('SRC_REM')
        self.TIPO = self.cel('TIPO')
        self.NCOMP = self.cel('NCOMP')
        self.BITS_F = self.cel('BITS_F')
        self.BITS_C = self.cel('BITS_C')
        self.BITS_K = self.cel('BITS_K')
        self.VPR = self.cel('VPR')
        self.SLOT = self.cel('SLOT')
        self.PW_PX = self.cel('PW_PX'); self.PH_PX = self.cel('PH_PX')
        self.NTRI = self.cel('NTRI')
        self.GIDX = self.cel('GIDX')
        self.RIDX = self.cel('RIDX')
        self.OVERFLOW = self.cel('OVERFLOW')
        self.FB_BASE = self.cel('FB_BASE')
        self.FB_OK = self.cel('FB_OK')
        self.W_NUM = self.cel('W_NUM')  # temporal de trabajo
        self.S_128 = self.cel('S_128')
        self.S_1 = self.cel('S_1')
        self.S_0 = self.cel('S_0')
        self.S_2 = self.cel('S_2')
        self.S_4 = self.cel('S_4')
        self.S_8 = self.cel('S_8')
        self.S_16 = self.cel('S_16')
        self.S_3 = self.cel('S_3')
        self.S_255 = self.cel('S_255')
        self.S_K = self.cel('S_K')  # constante 1 para _shift_add_bit
        self.cel('_501'); self.cel('_4s'); self.cel('_1001'); self.TSET = self.cel('_TSET')
        self.f._tset = self.TSET
        # pequeños temporales escalares (cerca de los escalares de estado)
        self.TS = self.cel('TS', 80)
        self._ts_const = [self.S_0, self.S_1, self.S_2, self.S_3]
        # registros de vértice empaquetados (7 nibbles x, 7 y, 4 colores x2)
        self.VREC = self.arr('VREC', 4 * MALLA_VSTRIDE)
        self.VRX = self.VREC
        self.VRA = self.VREC + MALLA_VSTRIDE
        self.VRB = self.VREC + 2 * MALLA_VSTRIDE
        self.VRC = self.VREC + 3 * MALLA_VSTRIDE
        # más escalares de trabajo (contiguos para marcas DYN/IDX cortas)
        self.WC = self.cel('WC', 220)
        self.GQUOTA = self.WC[0]
        self.NLEFT = self.WC[1]
        self.FLAG = self.WC[2]
        self.PRIMERO = self.WC[3]
        self.TIENE_PREV = self.WC[4]
        self.TARGET = self.WC[5]
        self.CNT = self.WC[6]
        self.CURPTR = self.WC[7]
        self.PREVPTR = self.WC[8]
        self.IPREV = self.WC[9]
        self.ICUR = self.WC[10]
        self.ROWCELLS = self.WC[11]
        self.FB_IDX = self.WC[12]
        self.FB_VAL = self.WC[13]
        self.FB_TMP = self.WC[14]
        self.PIX = self.WC[15]
        self.PIX_END = self.WC[16]
        self.XCNT = self.WC[17]
        self.XEND = self.WC[18]
        self.YCNT = self.WC[19]
        self.YEND = self.WC[20]
        self.XS = self.WC[21]
        self.IX0 = self.WC[22]
        self.IX1 = self.WC[23]
        self.IX2 = self.WC[24]
        self.IY0 = self.WC[25]
        self.IY1 = self.WC[26]
        self.IY2 = self.WC[27]
        self.XMIN = self.WC[28]
        self.XMAX = self.WC[29]
        self.YMIN = self.WC[30]
        self.YMAX = self.WC[31]
        self.FLAG2 = self.WC[32]
        self.FLAG3 = self.WC[33]
        self.TMP_A = self.WC[34]
        self.TMP_B = self.WC[35]
        self.TMP_C = self.WC[36]
        self.TMP_D = self.WC[37]
        self.TMP_E = self.WC[38]
        self.TMP_F = self.WC[39]
        self.TMP_G = self.WC[40]
        self.TMP_H = self.WC[41]
        self.BYTES = self.arr('BYTES', 8)
        self.OUT = self.BYTES
        self.VPR_CNT = self.WC[42]
        self.NPIX = self.WC[43]
        self.FBSZ = self.WC[44]
        self.FB_OFFC = self.WC[45]
        self.FB_SLOTO = self.WC[54]
        self.WID = self.WC[55]
        self.ISNEG = self.WC[56]
        self.NZERO = self.WC[57]
        self.INSIDE = self.WC[58]
        self.BR = self.WC[59]
        self.BG = self.WC[60]
        self.BB = self.WC[61]
        self.SUMB = self.WC[62]
        self.WCNT = self.WC[63]
        self.ROW_PAD = self.WC[79]  # 4*(PW_PX - WID) en bytes de framebuffer
        self.LT = self.cel('LT', 4)
        self.ROWREL = self.WC[46]
        self.COPY_I = self.WC[47]
        self.PATCH_CUR = self.WC[48]
        self.PATCH_PREV = self.WC[49]
        self.LOOPI = self.WC[50]
        self.LOOPJ = self.WC[51]
        self.TMP_I = self.WC[52]
        self.TMP_J = self.WC[53]

    def init_global(self):
        """Emite inicialización de constantes numéricas/escalares y tabla."""
        b = self.b
        f = self.f
        f.set_real(self.C_ZERO, 0.0)
        f.set_real(self.C_HALF, 0.5)
        f.set_real(self.C_ONE, 1.0)
        f.set_real(self.C_255, 255.0)
        f.set_real(self.C_2047, 2047.0)
        f.set_real(self.C_M2047, -2047.0)
        f.set_real(self.C_TEN, 10.0)
        f.set_real(self.C_01, 0.1)
        f.set_real(self.C_Q25, 0.25)
        f.set_real(self.C_Q125, 0.125)
        f.set_real(self.C_Q75, 0.75)
        f.set_real(self.C_2, 2.0)
        f.set_real(self.C_100, 100.0)
        f.init_tabla()
        b.clear(self.S_128); self._fijar_const_celda(self.S_128, 128)
        b.clear(self.S_1); b.set(self.S_1, 1)
        b.clear(self.S_0)
        b.clear(self.S_2); b.set(self.S_2, 2)
        b.clear(self.S_4); b.set(self.S_4, 4)
        b.clear(self.S_8); b.set(self.S_8, 8)
        b.clear(self.S_16); b.set(self.S_16, 16)
        b.clear(self.S_3); b.set(self.S_3, 3)
        b.clear(self.S_255); self._fijar_const_celda(self.S_255, 255)
        b.clear(self.S_K); b.set(self.S_K, 1)
        self._fijar_const_celda(self.S['_501'], 501); self._fijar_const_celda(self.S['_4s'], 4)
        self._fijar_const_celda(self.S['_1001'], 1001)
        for c in self.TS:
            b.clear(c)

    # -- lectura de bits del stream ---------------------------------------
    def _leer_siguiente_byte(self, out_cell):
        if self.leer_byte_cb is None:
            self.b.clear(out_cell)
            self.b.set(self.SRC_EOF, 1)
            return
        self.leer_byte_cb(self.b, out_cell)

    def leer_bit(self, out_cell):
        """Lee un bit MSB del stream en out_cell (0/1)."""
        b = self.b
        f = self.f
        T = self.TS
        cur, bitn, eof = self.SRC_CUR, self.SRC_BITN, self.SRC_EOF
        # si bitn==0 y no EOF: cargar byte
        b.clear(T[5]); cpb(b, bitn, T[5], T[6])
        def carga():
            b.clear(T[6]); cpb(b, eof, T[6], T[7])
            def tiene():
                self._leer_siguiente_byte(cur)
                # si el callback no encontro byte (eof=1), no fabricar bits
                b.clear(T[7]); cpb(b, eof, T[7], T[8])
                def cargado():
                    b.clear(bitn); b.set(bitn, 8)
                f._if_zero(T[7], cargado)
            # si eof==0 -> tiene
            self.f._if_zero(T[6], tiene)
        f._if_zero(T[5], carga)
        # si bitn==0 tras carga -> bit=0
        b.clear(T[5]); cpb(b, bitn, T[5], T[6])
        def sin_bits():
            b.clear(out_cell)
        f._if_zero(T[5], sin_bits)
        b.clear(T[5]); cpb(b, bitn, T[5], T[6])
        def con_bits():
            # bit = cur >= 128  (lt = cur < 128)
            b.clear(T[8]); b.clear(T[9]); b.clear(T[10]); b.clear(T[11]); b.clear(T[12])
            b.clear(T[13])
            b.lt(cur, self.S_128, T[8], T[9], T[10], T[11], scratch=T[12])
            f._not01(T[8], out_cell)
            b.clear(T[5]); cpb(b, out_cell, T[5], T[6])
            def resta128():
                b.clear(T[10]); cpb(b, cur, T[10], T[11])
                # cur -= 128 con bucle (<=255) o b.sub directo? valor puede 128..255
                # restamos 128 con 8 restas de 16 = b.sub(cur,16)*8
                for _ in range(8):
                    b.sub(cur, 16)
            b.if_(T[5], resta128)
            # cur <<= 1 (0..254)
            b.clear(T[14]); cpb(b, cur, T[14], T[15])
            b.clear(cur)
            cpb(b, T[14], cur, T[15])
            cpb(b, T[14], cur, T[15])
            b.sub(bitn, 1)
        b.if_(T[5], con_bits)
        b.clear(T[6]); b.clear(T[14])

    def leer_bits_scalar(self, bits_cell, out_cell):
        b = self.b
        f = self.f
        T = self.TS
        cnt = T[20]; bit = T[21]; tmp = T[22]; flag = T[23]
        b.clear(cnt); cpb(b, bits_cell, cnt, tmp)
        b.clear(out_cell)
        def paso():
            self.leer_bit(bit)
            # out = out*2 + bit
            b.clear(tmp); cpb(b, out_cell, tmp, flag)
            b.clear(out_cell)
            cpb(b, tmp, out_cell, flag)
            cpb(b, tmp, out_cell, flag)
            b.clear(flag); cpb(b, bit, flag, tmp)
            def suma1():
                b.add(out_cell, 1)
            b.if_(flag, suma1)
            b.sub(cnt, 1)
        b.while_(cnt, paso)

    def _shift_add_bit_num(self, dest_num, bit_cell):
        """dest = dest*2 + bit/2 sobre Q16.16 (acumula raw/2 en 0..32767.5)."""
        b = self.b
        f = self.f
        T = self.TS
        with f.reservar(16) as w:
            loc = w[0]
            f._load(dest_num, loc)
            carry = T[26]; t = T[27]; lt = T[28]; a = T[29]; u = T[30]; v = T[31]; scr = T[32]; tmp = T[36]; flag = T[37]
            # multiplicar por 2
            b.clear(carry)
            for i in range(8):
                b.clear(t)
                cpb(b, loc + i, t, tmp)
                cpb(b, loc + i, t, tmp)
                cpb(b, carry, t, tmp)
                b.clear(lt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr); b.clear(tmp)
                b.lt(t, self.S_16, lt, a, u, v, scratch=scr)
                b.clear(loc + i); cpb(b, t, loc + i, tmp)
                b.clear(tmp)
                b.clear(flag); cpb(b, lt, flag, tmp)
                def resta(i=i):
                    b.sub(loc + i, 16)
                f._if_zero(flag, resta)
                b.clear(carry); f._not01(lt, carry)
            # sumar bit/2 = 8/16 en nibble 3 con acarreo a nibbles 4..7
            b.clear(flag); cpb(b, bit_cell, flag, tmp)
            def suma_bit():
                b.add(loc + 3, 8)
                b.clear(lt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr); b.clear(tmp)
                b.lt(loc + 3, self.S_16, lt, a, u, v, scratch=scr)
                b.clear(flag); cpb(b, lt, flag, tmp)
                def resta3():
                    b.sub(loc + 3, 16)
                f._if_zero(flag, resta3)
                b.clear(carry); f._not01(lt, carry)
                for i in range(4, 8):
                    b.clear(t)
                    cpb(b, loc + i, t, tmp)
                    cpb(b, carry, t, tmp)
                    b.clear(lt); b.clear(a); b.clear(u); b.clear(v); b.clear(scr); b.clear(tmp)
                    b.lt(t, self.S_16, lt, a, u, v, scratch=scr)
                    b.clear(loc + i); cpb(b, t, loc + i, tmp)
                    b.clear(tmp)
                    b.clear(flag); cpb(b, lt, flag, tmp)
                    def resta(i=i):
                        b.sub(loc + i, 16)
                    f._if_zero(flag, resta)
                    b.clear(carry); f._not01(lt, carry)
            b.if_(flag, suma_bit)
            f._store(loc, dest_num)

    def leer_bits_num(self, bits_cell, dest_num):
        b = self.b
        f = self.f
        T = self.TS
        cnt = T[33]; bit = T[34]; tmp = T[35]
        f.clear(dest_num)
        b.clear(cnt); cpb(b, bits_cell, cnt, tmp)
        def paso():
            self.leer_bit(bit)
            self._shift_add_bit_num(dest_num, bit)
            b.sub(cnt, 1)
        b.while_(cnt, paso)

    # -- parámetros: Decode, Matrix, ColorSpace, bits ----------------------
    def _preparar_max(self, bits_cell, max_num):
        b = self.b
        f = self.f
        T = self.TS
        f.clear(max_num)
        cnt = T[40]
        b.clear(cnt); cpb(b, bits_cell, cnt, T[41])
        def paso():
            self._shift_add_bit_num(max_num, self.S_1)
            b.sub(cnt, 1)
        b.while_(cnt, paso)

    def preparar_afines(self):
        """Calcula matriz combinada, afín u,v->px,py y colores (runtime)."""
        b = self.b
        f = self.f
        PG, SH, CMB = self.PG, self.SH, self.CMB
        T1, T2, T3 = self.T1, self.T2, self.T3
        self._preparar_max(self.BITS_C, self.MAXC)
        self._preparar_max(self.BITS_K, self.MAXK)
        # CMB = PG o SH ; tupla [a b c d e f]: x'=a*x+c*y+e
        f.mul(PG[0], SH[0], T1); f.mul(PG[2], SH[1], T2); f.add(T1, T2, CMB[0])
        f.mul(PG[1], SH[0], T1); f.mul(PG[3], SH[1], T2); f.add(T1, T2, CMB[1])
        f.mul(PG[0], SH[2], T1); f.mul(PG[2], SH[3], T2); f.add(T1, T2, CMB[2])
        f.mul(PG[1], SH[2], T1); f.mul(PG[3], SH[3], T2); f.add(T1, T2, CMB[3])
        f.mul(PG[0], SH[4], T1); f.mul(PG[2], SH[5], T2)
        f.add(T1, T2, T3); f.add(T3, PG[4], CMB[4])
        f.mul(PG[1], SH[4], T1); f.mul(PG[3], SH[5], T2)
        f.add(T1, T2, T3); f.add(T3, PG[5], CMB[5])
        # spans de Decode y afines por muestra cruda normalizada
        f.sub(self.DEC[1], self.DEC[0], T1)   # dx
        f.sub(self.DEC[3], self.DEC[2], T2)   # dy
        f.mul(T1, CMB[0], self.AX)
        f.mul(T2, CMB[2], self.BX)
        f.mul(self.DEC[0], CMB[0], T1)
        f.mul(self.DEC[2], CMB[2], T2)
        f.add(T1, T2, T3); f.add(T3, CMB[4], self.CX)
        f.sub(self.DEC[1], self.DEC[0], T1)
        f.sub(self.DEC[3], self.DEC[2], T2)
        f.mul(T1, CMB[1], self.AY)
        f.mul(T2, CMB[3], self.BY)
        f.mul(self.DEC[0], CMB[1], T1)
        f.mul(self.DEC[2], CMB[3], T2)
        f.add(T1, T2, T3); f.add(T3, CMB[5], self.CY)
        # dividir coeficientes por maxraw (una vez)
        f.div(self.AX, self.MAXC, self.AX)
        f.div(self.BX, self.MAXC, self.BX)
        f.div(self.AY, self.MAXC, self.AY)
        f.div(self.BY, self.MAXC, self.BY)
        # colores: CA = span/MAXK*255, CB = min*255
        for c in range(4):
            f.sub(self.DEC[5 + 2 * c], self.DEC[4 + 2 * c], T1)
            f.mul(T1, self.C_255, self.CA[c])
            f.div(self.CA[c], self.MAXK, self.CA[c])
            f.mul(self.DEC[4 + 2 * c], self.C_255, self.CB[c])

    # -- conversión celda entera pequeña -> número Q16.16 ------------------
    def celda_a_fijo(self, cell_src, dst_num):
        b = self.b
        f = self.f
        T = self.TS
        f.clear(dst_num)
        cnt = T[42]; tmp = T[43]
        b.clear(cnt); cpb(b, cell_src, cnt, tmp)
        def paso():
            f.add(dst_num, self.C_ONE, dst_num)
            b.sub(cnt, 1)
        b.while_(cnt, paso)

    def _num_a_byte_redondeado(self, num, out_cell):
        """Color Q16.16 limitado a [0,255] -> byte con redondeo (floor+0.5)."""
        b = self.b
        f = self.f
        T = self.TS
        f.add(num, self.C_HALF, self.T1)
        f.limitar(self.T1, self.C_ZERO, self.C_255, self.T2)
        # parte entera = nibble4 + 16*nibble5 (<=255)
        b.clear(out_cell)
        cpb(b, self.T2 + 4, out_cell, T[44])
        cnt = T[45]
        b.clear(cnt); cpb(b, self.T2 + 5, cnt, T[44])
        def paso():
            b.add(out_cell, 16)
            b.sub(cnt, 1)
        b.while_(cnt, paso)

    def _pack_coord(self, num, dst_base):
        """Copia los 7 nibbles bajos de num (coordenada Q16.16 acotada)."""
        b = self.b
        f = self.f
        T = self.TS
        f.limitar(num, self.C_M2047, self.C_2047, self.T3)
        for k in range(7):
            b.clear(dst_base + k)
            cpb(b, self.T3 + k, dst_base + k, T[44])

    def _guardar_vertice(self, rec_base):
        """Decodifica un vértice del stream en rec_base (22 celdas)."""
        b = self.b
        f = self.f
        T = self.TS
        self._limpiar_rec(rec_base)
        # coordenadas crudas -> píxel (coeficientes ya normalizados)
        self.leer_bits_num(self.BITS_C, self.U)
        self.leer_bits_num(self.BITS_C, self.V)
        f.mul(self.U, self.AX, self.T1)
        f.mul(self.V, self.BX, self.T2)
        f.add(self.T1, self.T2, self.T3)
        f.add(self.T3, self.CX, self.VX)
        f.mul(self.U, self.AY, self.T1)
        f.mul(self.V, self.BY, self.T2)
        f.add(self.T1, self.T2, self.T3)
        f.add(self.T3, self.CY, self.VY)
        self._pack_coord(self.VX, rec_base)
        self._pack_coord(self.VY, rec_base + 7)
        # componentes de color (se decodifican solo las ncomp reales)
        for c in range(4):
            b.clear(T[46])
            b.lt(self.TS_C(c), self.NCOMP, T[46], T[47], T[48], T[49],
                 scratch=T[50])
            def haz(c=c):
                self.leer_bits_num(self.BITS_K, self.RAW)
                f.mul(self.RAW, self.CA[c], self.T1)
                f.add(self.T1, self.CB[c], self.T2)
                f.add(self.T2, self.C_HALF, self.T2)
                f.limitar(self.T2, self.C_ZERO, self.C_255, self.T3)
                b.clear(rec_base + 14 + 2 * c)
                cpb(b, self.T3 + 4, rec_base + 14 + 2 * c, T[44])
                b.clear(rec_base + 15 + 2 * c)
                cpb(b, self.T3 + 5, rec_base + 15 + 2 * c, T[44])
            b.if_(T[46], haz)

    def TS_C(self, c):
        return self._ts_const[c]

    # -- geometría y framebuffer en la cola de PDF_BASE -------------------
    def _escribir_arena(self, idx_cell, val_cell):
        import inflate as _inf
        _inf.escribir_dinamico(self.b, MALLA_ARENA_BASE, idx_cell, val_cell,
                               self.FB_TMP)

    def _leer_arena(self, idx_cell, out_cell):
        import inflate as _inf
        _inf.leer_dinamico(self.b, MALLA_ARENA_BASE, idx_cell, out_cell,
                           self.FB_TMP)

    def _limpiar_rec(self, rec):
        b = self.b
        for i in range(MALLA_VSTRIDE):
            b.clear(rec + i)

    def _copiar_celdas(self, src, dst, n):
        b = self.b
        for i in range(n):
            b.clear(dst + i)
            cpb(b, src + i, dst + i, self.TS[44])

    def _fijar_const_celda(self, cell, valor):
        self.f.setc(cell, int(valor))

    def inicializar_geometria(self):
        """Deja listos GIDX/NTRI/GQUOTA y limpia la geometría lógica."""
        b = self.b
        self._fijar_const_celda(self.GIDX, MALLA_PDF_GEOM_OFF)
        b.clear(self.NTRI)
        b.clear(self.OVERFLOW)
        self._fijar_const_celda(self.GQUOTA, MALLA_MAX_TRIS)
        b.clear(self.PRIMERO); b.set(self.PRIMERO, 1)
        b.clear(self.TIENE_PREV)

    def agregar_triangulo(self, rec_a, rec_b, rec_c):
        """Copia tres registros de vértice a la geometría arena."""
        b = self.b
        T = self.TS
        # si cupo==0: OVERFLOW=1 y no escribe
        b.clear(T[60]); cpb(b, self.GQUOTA, T[60], T[61])
        def escribe():
            for rec in (rec_a, rec_b, rec_c):
                for i in range(MALLA_VSTRIDE):
                    self._escribir_arena(self.GIDX, rec + i)
                    b.add(self.GIDX, 1)
            b.add(self.NTRI, 1)
            b.sub(self.GQUOTA, 1)
        b.if_(T[60], escribe)
        b.clear(T[60]); cpb(b, self.GQUOTA, T[60], T[61])
        def lleno():
            b.set(self.OVERFLOW, 1)
        b.if_zero(T[60], lleno, T[61])

    def _leer_registro_arena(self, ptr_cell, rec_dest, avanzar=True):
        """Lee un registro de 22 celdas desde arena en ptr_cell."""
        b = self.b
        T = self.TS
        for i in range(MALLA_VSTRIDE):
            self._leer_arena(ptr_cell, T[62])
            b.clear(rec_dest + i)
            cpb(b, T[62], rec_dest + i, T[63])
            if avanzar:
                b.add(ptr_cell, 1)

    def _copiar_registro_arena(self, ptr_src, ptr_dst, n, out_tmp=None):
        """Copia n celdas de arena[ptr_src] a arena[ptr_dst]."""
        b = self.b
        T = self.TS
        cnt = T[64]
        b.clear(cnt); cpb(b, n, cnt, T[65])
        tmp = T[62]
        def paso():
            self._leer_arena(ptr_src, tmp)
            self._escribir_arena(ptr_dst, tmp)
            b.add(ptr_src, 1)
            b.add(ptr_dst, 1)
            b.sub(cnt, 1)
        b.while_(cnt, paso)

    def preparar_fb(self):
        """Calcula y limpia el framebuffer RGBA del sombreado actual.

        Usa la celda SLOT (índice de ranura actual, copiada por el lector) y
        el tamaño W/H de la página (PW_PX/PH_PX).  Deja FB_OK=1 y FB_BASE
        con el desplazamiento (índice en arena desde PDF_BASE) si cabe.
        """
        b = self.b
        f = self.f
        T = self.TS
        b.clear(self.FB_OK)
        # restricciones: PDF debe terminar antes de la zona reservada
        # (comprobado en el parser con LEN); aquí comprobamos tamaño página y
        # ranura.
        # Si W>500 o H>500 sólo se admite slot 0.
        b.clear(self.TMP_A)
        b.lt(self.PW_PX, self._const501, self.TMP_A, self.TS[51],
             self.TS[52], self.TS[53], scratch=self.TS[54])
        b.clear(self.TMP_B)
        b.lt(self.PH_PX, self._const501, self.TMP_B, self.TS[51],
             self.TS[52], self.TS[53], scratch=self.TS[54])
        # f_grande = !(W<=500 y H<=500) = W>=501 o H>=501
        b.clear(T[51]); f._not01(self.TMP_A, T[51])
        b.clear(T[52]); f._not01(self.TMP_B, T[52])
        b.clear(T[53]); f._or01(T[51], T[52], T[53])
        # si página grande y SLOT != 0 -> falla
        b.clear(T[54]); cpb(b, self.SLOT, T[54], T[55])
        b.clear(T[56]); f._not01(T[54], T[56])  # 1 si slot==0
        b.clear(T[57]); f._and01(T[53], T[56], T[57])  # grande y slot !=0? no: f_not_pero...
        # rehacer: permitir si (no grande) o (slot==0)
        b.clear(T[57]); f._or01(self.TMP_A, self.TMP_B, T[57])
        f._not01(T[57], T[58])  # 1 si pagina <=500
        b.clear(T[54]); cpb(b, self.SLOT, T[54], T[55])
        f._not01(T[54], T[59])  # 1 si slot==0
        b.clear(T[60]); f._or01(T[58], T[59], T[60])
        # T60=1 si admitido
        # comprobar SLOT <=3 en pagina pequeña; en grande slot==0 ya.
        b.clear(T[61])
        self._lt_cells(T[54], self._const4s, T[61])
        # T54 es slot; permitir (T60 and (T58 or slot<4)) -> como T58 -> <=3
        b.clear(T[62]); f._and01(T[58], T[61], T[62])
        b.clear(T[63]); f._or01(T[60], T[62], T[63])
        # simplificar: T60 ya incluye slot==0 en grande; comprobar pagina pequena -> slot<=3
        # (si pagina grande y slot>0 ya T60=0)
        b.clear(T[64]); cpb(b, T[63], T[64], T[65])
        def cabe():
            # calcular NPIX = W*H por suma (W,H<=1000)
            b.clear(self.NPIX)
            cnt = T[66]; wc = T[67]; tmp = T[68]
            b.clear(cnt); cpb(b, self.PH_PX, cnt, tmp)
            b.clear(wc); cpb(b, self.PW_PX, wc, tmp)
            def fila():
                dec = T[69]; b.clear(dec); cpb(b, self.PW_PX, dec, tmp)
                def col():
                    b.add(self.NPIX, 1)
                    b.sub(dec, 1)
                b.while_(dec, col)
                # NPIX ya se incrementa PW_PX veces por fila via col; usar wc? 
                b.sub(cnt, 1)
            # corregir: bucle fila con suma de PW_PX
            b.clear(self.NPIX)
            b.clear(cnt); cpb(b, self.PH_PX, cnt, tmp)
            def fila2():
                b.clear(wc); cpb(b, self.PW_PX, wc, tmp)
                def col2():
                    b.add(self.NPIX, 1)
                    b.sub(wc, 1)
                b.while_(wc, col2)
                b.sub(cnt, 1)
            b.while_(cnt, fila2)
            # FBSZ = 4*NPIX por suma 4 veces de NPIX via bucle corto
            b.clear(self.FBSZ)
            k = T[70]; b.clear(k); b.set(k, 4)
            def cuatro():
                b.clear(wc); cpb(b, self.NPIX, wc, tmp)
                def sum():
                    b.add(self.FBSZ, 1)
                    b.sub(wc, 1)
                b.while_(wc, sum)
                b.sub(k, 1)
            b.while_(k, cuatro)
            # FB_BASE = FB_OFF + FBSZ*SLOT  (constante -> copia por bucle)
            self._fijar_const_celda(self.FB_BASE, MALLA_PDF_FB_OFF)
            b.clear(cnt); cpb(b, self.SLOT, cnt, tmp)
            def sum_slot():
                b.clear(wc); cpb(b, self.FBSZ, wc, tmp)
                def sum_fb():
                    b.add(self.FB_BASE, 1)
                    b.sub(wc, 1)
                b.while_(wc, sum_fb)
                b.sub(cnt, 1)
            b.while_(cnt, sum_slot)
            # limpiar canal alfa (cada 4 celdas)
            b.clear(self.FB_IDX); cpb(b, self.FB_BASE, self.FB_IDX, tmp)
            b.add(self.FB_IDX, 3)
            b.clear(self.FB_VAL)
            b.clear(cnt); cpb(b, self.NPIX, cnt, tmp)
            def limpia():
                self._escribir_arena(self.FB_IDX, self.FB_VAL)
                b.add(self.FB_IDX, 4)
                b.sub(cnt, 1)
            b.while_(cnt, limpia)
            b.clear(self.FB_OK); b.set(self.FB_OK, 1)
        b.if_(T[64], cabe)

    # constantes escalares usadas en preparar_fb
    @property
    def _const501(self):
        return self.S['_501']

    @property
    def _const4s(self):
        return self.S['_4s']

    # -- rasterizador ------------------------------------------------------
    def _lt_cells(self, a, b_, out):
        b = self.b
        LT = self.LT
        b.lt(a, b_, out, LT[0], LT[1], LT[2], scratch=LT[3])

    def _num_a_byte_rapido(self, num, out_cell):
        """Q16.16 -> byte con redondeo y saturación a [0,255] (sin limitar)."""
        b = self.b
        f = self.f
        T = self.TS
        f.add(num, self.C_HALF, self.T1)
        b.clear(out_cell)
        # T55 = 1 si positivo (nibble7 < 8)
        b.clear(T[55])
        self._lt_cells(self.T1 + 7, self.S_8, T[55])
        # T56 = 1 si negativo
        b.clear(T[56]); f._not01(T[55], T[56])
        # si positivo: comprobar nibbles altos 6/7
        b.clear(T[57])
        def positivo():
            b.clear(T[57]); cpb(b, self.T1 + 6, T[57], T[58])
            cpb(b, self.T1 + 7, T[57], T[58])
            def hi():
                b.clear(out_cell); self._fijar_const_celda(out_cell, 255)
            b.if_(T[57], hi)
            # si no hay altos: byte = nib4 + 16*nib5
            b.clear(T[57]); cpb(b, self.T1 + 6, T[57], T[58])
            cpb(b, self.T1 + 7, T[57], T[58])
            b.clear(T[59]); f._not01(T[57], T[59])
            def bajo():
                self._byte_de_num_sin_limite(self.T1, out_cell)
            b.if_(T[59], bajo)
        b.if_(T[55], positivo)

    def _byte_de_num_sin_limite(self, num, out_cell):
        b = self.b
        T = self.TS
        b.clear(out_cell)
        cpb(b, num + 4, out_cell, T[57])
        cnt = T[58]
        b.clear(cnt); cpb(b, num + 5, cnt, T[57])
        def paso():
            b.add(out_cell, 16)
            b.sub(cnt, 1)
        b.while_(cnt, paso)

    def _coord_a_indice(self, num, max_cell, out):
        """Píxel entero (truncado) de una coordenada, acotado a [0,max]."""
        b = self.b
        f = self.f
        T = self.TS
        # signo
        b.clear(T[60])
        self._lt_cells(num + 7, self.S_8, T[60])  # T60=1 si positivo
        b.clear(out)
        def positivo():
            b.clear(out)
            cpb(b, num + 4, out, T[61])
            cnt = T[62]
            b.clear(cnt); cpb(b, num + 5, cnt, T[61])
            def p1():
                b.add(out, 16); b.sub(cnt, 1)
            b.while_(cnt, p1)
            b.clear(cnt); cpb(b, num + 6, cnt, T[61])
            def p2():
                b.add(out, 256); b.sub(cnt, 1)
            b.while_(cnt, p2)
            # acotar a max_cell
            b.clear(T[63])
            self._lt_cells(out, max_cell, T[63])  # out<max?
            b.clear(T[64]); f._not01(T[63], T[64])
            def cap():
                b.clear(out); cpb(b, max_cell, out, T[61])
            b.if_(T[64], cap)
        b.if_(T[60], positivo)

    def _min_cell(self, a, b_, out):
        self.b.clear(out)
        cpb(self.b, a, out, self.TS[61])

    def _cargar_vertice_en_nums(self, rec, xs, ys, cols):
        b = self.b
        T = self.TS
        # x
        for k in range(7):
            b.clear(xs + k); cpb(b, rec + k, xs + k, T[44])
        b.clear(T[40]); self._lt_cells(rec + 6, self.S_8, T[40])
        b.clear(xs + 7)
        b.clear(T[41]); self.f._not01(T[40], T[41])
        def negx():
            b.clear(xs + 7); b.set(xs + 7, 15)
        b.if_(T[41], negx)
        # y
        for k in range(7):
            b.clear(ys + k); cpb(b, rec + 7 + k, ys + k, T[44])
        b.clear(T[40]); self._lt_cells(rec + 13, self.S_8, T[40])
        b.clear(ys + 7)
        b.clear(T[41]); self.f._not01(T[40], T[41])
        def negy():
            b.clear(ys + 7); b.set(ys + 7, 15)
        b.if_(T[41], negy)
        # colores
        for c in range(4):
            self.f.clear(cols[c])
            cpb(b, rec + 14 + 2 * c, cols[c] + 4, T[44])
            cpb(b, rec + 14 + 2 * c + 1, cols[c] + 5, T[44])

    def _leer_y_cargar_vertice(self, ptr, xs, ys, cols):
        self._leer_registro_arena(ptr, self.VRX)
        self._cargar_vertice_en_nums(self.VRX, xs, ys, cols)

    def _swap_nums(self, a, c):
        self.f.copy(a, self.T6)
        self.f.copy(c, a)
        self.f.copy(self.T6, c)

    def _configurar_color_escritura(self):
        """Emite la escritura de BYTES[0..3] convertidos a RGB y avanza FB_IDX."""
        b = self.b
        f = self.f
        T = self.TS
        BY = self.BYTES
        # convertimos cada componente activo a byte en BY[0..3]
        for c in range(4):
            b.clear(T[45])
            self._lt_cells(self._ts_const[c], self.NCOMP, T[45])
            # si c < ncomp: convertir COL[c]
            def conv(c=c):
                self._num_a_byte_rapido(self.COL[c], BY + c)
            b.if_(T[45], conv)
        # salida RGB en BR/BG/BB según NCOMP
        b.clear(self.BR); b.clear(self.BG); b.clear(self.BB)
        # ncomp==1
        b.clear(T[46]); b.clear(T[47]); b.eq_char(self.NCOMP, 1, T[46], T[47], T[48])
        def gris():
            cpb(b, BY, self.BR, T[49])
            cpb(b, BY, self.BG, T[49])
            cpb(b, BY, self.BB, T[49])
        b.if_(T[46], gris)
        b.clear(T[46]); b.clear(T[47]); b.eq_char(self.NCOMP, 3, T[46], T[47], T[48])
        def rgb():
            cpb(b, BY, self.BR, T[49])
            cpb(b, BY + 1, self.BG, T[49])
            cpb(b, BY + 2, self.BB, T[49])
        b.if_(T[46], rgb)
        b.clear(T[46]); b.clear(T[47]); b.eq_char(self.NCOMP, 4, T[46], T[47], T[48])
        def cmyk():
            kk = BY + 3
            for idx, out in ((0, self.BR), (1, self.BG), (2, self.BB)):
                b.clear(T[50]); cpb(b, BY + idx, T[50], T[49])
                cpb(b, kk, T[50], T[49])
                # min(255, sum): si sum>255 -> 255; restar 255 con b.lt
                b.clear(T[51]); b.lt(T[50], self.S_255, T[51], T[52],
                                     T[53], T[54], scratch=T[55])
                b.clear(T[56]); f._not01(T[51], T[56])
                def cap():
                    b.clear(T[50]); self._fijar_const_celda(T[50], 255)
                b.if_(T[56], cap)
                b.clear(out)
                # out = 255 - sum
                self._fijar_const_celda(out, 255)
                b.clear(T[57]); cpb(b, T[50], T[57], T[49])
                def resta():
                    b.sub(out, 1); b.sub(T[57], 1)
                b.while_(T[57], resta)
                b.clear(T[57])
        b.if_(T[46], cmyk)

    def _tc_c(self, c):
        return [7, 8, 9, 10][c]

    def emitir_pixeles(self):
        """Recorre los NTRI triángulos de la geometría y pinta en el fb."""
        b = self.b
        f = self.f
        T = self.TS
        # salida si NTRI==0 o FB_OK==0 o OVERFLOW
        b.clear(T[10]); cpb(b, self.FB_OK, T[10], T[11])
        def hay_fb():
            b.clear(T[12]); cpb(b, self.NTRI, T[12], T[13])
            def hay_tris():
                # RIDX = GEOM_OFF; NLEFT = NTRI
                self._fijar_const_celda(self.RIDX, MALLA_PDF_GEOM_OFF)
                b.clear(self.NLEFT); cpb(b, self.NTRI, self.NLEFT, T[14])
                def bucle_tri():
                    # cargar los tres registros
                    self._leer_registro_arena(self.RIDX, self.VRA)
                    self._leer_registro_arena(self.RIDX, self.VRB)
                    self._leer_registro_arena(self.RIDX, self.VRC)
                    self._cargar_vertice_en_nums(self.VRA, self.XV[0], self.YV[0], self.CV[0])
                    self._cargar_vertice_en_nums(self.VRB, self.XV[1], self.YV[1], self.CV[1])
                    self._cargar_vertice_en_nums(self.VRC, self.XV[2], self.YV[2], self.CV[2])
                    X0, X1, X2 = self.XV
                    Y0, Y1, Y2 = self.YV
                    T1, T2, T3, T4 = self.T1, self.T2, self.T3, self.T4
                    # bbox aproximado
                    for idx, (num, maxc, out) in enumerate((
                            (X0, self.PW_PX, self.IX0), (X1, self.PW_PX, self.IX1),
                            (X2, self.PW_PX, self.IX2),
                            (Y0, self.PH_PX, self.IY0), (Y1, self.PH_PX, self.IY1),
                            (Y2, self.PH_PX, self.IY2))):
                        self._coord_a_indice(num, maxc, out)
                    # min/max simple con lt
                    def minmax(a, c, mn, mx):
                        # mn = min(a,c), mx=max(a,c)
                        b.clear(T[40]); self._lt_cells(a, c, T[40])
                        b.clear(mn); b.clear(mx)
                        def a_menor():
                            cpb(b, a, mn, T[41]); cpb(b, c, mx, T[41])
                        b.if_(T[40], a_menor)
                        b.clear(T[40]); self._lt_cells(a, c, T[40])
                        b.clear(T[42]); f._not01(T[40], T[42])
                        def c_menor():
                            cpb(b, c, mn, T[41]); cpb(b, a, mx, T[41])
                        b.if_(T[42], c_menor)
                    b.clear(self.XMIN); b.clear(self.XMAX)
                    minmax(self.IX0, self.IX1, self.XMIN, self.XMAX)
                    # ahora con IX2 conservando max/min
                    b.clear(self.TMP_A); b.clear(self.TMP_B)
                    b.clear(T[40]); self._lt_cells(self.XMIN, self.IX2, T[40])
                    b.clear(T[42]); f._not01(T[40], T[42])
                    def x_min_a():
                        cpb(b, self.XMIN, self.TMP_A, T[41])
                    b.if_(T[40], x_min_a)
                    def x_min_b():
                        cpb(b, self.IX2, self.TMP_A, T[41])
                    b.if_(T[42], x_min_b)
                    b.clear(T[40]); self._lt_cells(self.XMAX, self.IX2, T[40])
                    b.clear(T[42]); f._not01(T[40], T[42])
                    def x_max_a():
                        cpb(b, self.IX2, self.TMP_B, T[41])
                    b.if_(T[40], x_max_a)
                    def x_max_b():
                        cpb(b, self.XMAX, self.TMP_B, T[41])
                    b.if_(T[42], x_max_b)
                    b.clear(self.XMIN); cpb(b, self.TMP_A, self.XMIN, T[41])
                    b.clear(self.XMAX); cpb(b, self.TMP_B, self.XMAX, T[41])
                    b.clear(self.YMIN); b.clear(self.YMAX)
                    minmax(self.IY0, self.IY1, self.YMIN, self.YMAX)
                    b.clear(self.TMP_A); b.clear(self.TMP_B)
                    b.clear(T[40]); self._lt_cells(self.YMIN, self.IY2, T[40])
                    b.clear(T[42]); f._not01(T[40], T[42])
                    def y_min_a():
                        cpb(b, self.YMIN, self.TMP_A, T[41])
                    b.if_(T[40], y_min_a)
                    def y_min_b():
                        cpb(b, self.IY2, self.TMP_A, T[41])
                    b.if_(T[42], y_min_b)
                    b.clear(T[40]); self._lt_cells(self.YMAX, self.IY2, T[40])
                    b.clear(T[42]); f._not01(T[40], T[42])
                    def y_max_a():
                        cpb(b, self.IY2, self.TMP_B, T[41])
                    b.if_(T[40], y_max_a)
                    def y_max_b():
                        cpb(b, self.YMAX, self.TMP_B, T[41])
                    b.if_(T[42], y_max_b)
                    b.clear(self.YMIN); cpb(b, self.TMP_A, self.YMIN, T[41])
                    b.clear(self.YMAX); cpb(b, self.TMP_B, self.YMAX, T[41])
                    # x_end = min(W, XMAX+1); y_end idem
                    b.clear(self.XEND); cpb(b, self.XMAX, self.XEND, T[41])
                    b.add(self.XEND, 1)
                    b.clear(T[40]); self._lt_cells(self.XEND, self.PW_PX, T[40])
                    b.clear(T[42]); f._not01(T[40], T[42])
                    def capx():
                        b.clear(self.XEND); cpb(b, self.PW_PX, self.XEND, T[41])
                    b.if_(T[42], capx)
                    b.clear(self.YEND); cpb(b, self.YMAX, self.YEND, T[41])
                    b.add(self.YEND, 1)
                    b.clear(T[40]); self._lt_cells(self.YEND, self.PH_PX, T[40])
                    b.clear(T[42]); f._not01(T[40], T[42])
                    def capy():
                        b.clear(self.YEND); cpb(b, self.PH_PX, self.YEND, T[41])
                    b.if_(T[42], capy)
                    # PFX/PFY = XMIN+0.5 / YMIN+0.5 (sin escalar) y diferencia
                    # al vertice 0 para el color inicial.
                    self.celda_a_fijo(self.XMIN, self.PFX)
                    f.add(self.PFX, self.C_HALF, self.PFX)
                    self.celda_a_fijo(self.YMIN, self.PFY)
                    f.add(self.PFY, self.C_HALF, self.PFY)
                    f.sub(self.PFX, X0, self.P_TMP)
                    f.sub(self.PFY, Y0, self.P_TMP2)
                    # Escala K=1/32: area y aristas Q16.16 (hasta 1e6 en
                    # 1000x1000) quedan en ~976 (< 32768).
                    Kq = self.C_Q125
                    Kq2 = self.C_Q25
                    for num in (X0, X1, X2, Y0, Y1, Y2):
                        f.mul(num, Kq, num)
                        f.mul(num, Kq2, num)
                    # area
                    f.sub(X1, X0, T1); f.sub(Y2, Y0, T2); f.mul(T1, T2, T3)
                    f.sub(X2, X0, T1); f.sub(Y1, Y0, T2); f.mul(T1, T2, T4)
                    f.sub(T3, T4, self.AREA)
                    f.is_zero(self.AREA, T[30])
                    b.clear(T[31]); f._not01(T[30], T[31])
                    def area_nz():
                        f.is_neg(self.AREA, self.ISNEG)
                        b.clear(T[32]); cpb(b, self.ISNEG, T[32], T[33])
                        def swap():
                            self._swap_nums(X1, X2)
                            self._swap_nums(Y1, Y2)
                            for c in range(4):
                                self._swap_nums(self.CV[1][c], self.CV[2][c])
                            f.neg(self.AREA, self.AREA)
                        b.if_(T[32], swap)
                        f.div(self.C_ONE, self.AREA, self.INVA)
                        # derivadas de los pesos
                        f.sub(Y1, Y2, self.EX[0])
                        f.sub(Y2, Y0, self.EX[1])
                        f.sub(Y0, Y1, self.EX[2])
                        f.sub(X2, X1, self.EY[0])
                        f.sub(X0, X2, self.EY[1])
                        f.sub(X1, X0, self.EY[2])
                        # EX/EY en coords escaladas (K*orig): otra K -> K^2*orig
                        # = incremento de W por pixel y base del gradiente.
                        for _n in (self.EX + self.EY):
                            f.mul(_n, Kq, _n)
                            f.mul(_n, Kq2, _n)
                        def triangulo_valido():
                            # ancho y alto
                            b.clear(self.WID); cpb(b, self.XEND, self.WID, T[41])
                            b.clear(T[44]); cpb(b, self.XMIN, T[44], T[41])
                            def rw():
                                b.sub(self.WID, 1); b.sub(T[44], 1)
                            b.while_(T[44], rw)
                            
                            b.clear(self.WCNT)
                            cpb(b, self.YEND, self.WCNT, T[41])
                            b.clear(T[44]); cpb(b, self.YMIN, T[44], T[41])
                            def rh():
                                b.sub(self.WCNT, 1); b.sub(T[44], 1)
                            b.while_(T[44], rh)
                            # ROW_PAD = 4 * (PW_PX - WID)
                            b.clear(self.ROW_PAD)
                            b.clear(T[45]); cpb(b, self.PW_PX, T[45], T[41])
                            b.clear(T[46]); cpb(b, self.WID, T[46], T[41])
                            def resta_pad():
                                b.sub(T[45], 1); b.sub(T[46], 1)
                            b.while_(T[46], resta_pad)
                            b.clear(T[46]); b.set(T[46], 4)
                            def mul4_pad():
                                tmpc = T[47]; b.clear(tmpc)
                                cpb(b, T[45], tmpc, T[41])
                                def addp():
                                    b.add(self.ROW_PAD, 1); b.sub(tmpc, 1)
                                b.while_(tmpc, addp)
                                b.sub(T[46], 1)
                            b.while_(T[46], mul4_pad)
                            # Punto de muestreo escalado (K*(XMIN+0.5), K*(YMIN+0.5))
                            f.copy(self.PFX, self.T5)
                            f.mul(self.T5, Kq, self.T5); f.mul(self.T5, Kq2, self.T5)
                            f.copy(self.PFY, self.T6)
                            f.mul(self.T6, Kq, self.T6); f.mul(self.T6, Kq2, self.T6)
                            # W0,W1,W2 en el primer píxel (coords escaladas)
                            f.sub(X1, self.T5, T1); f.sub(Y2, self.T6, T2); f.mul(T1, T2, T3)
                            f.sub(X2, self.T5, T1); f.sub(Y1, self.T6, T2); f.mul(T1, T2, T4)
                            f.sub(T3, T4, self.RW[0])
                            f.sub(X2, self.T5, T1); f.sub(Y0, self.T6, T2); f.mul(T1, T2, T3)
                            f.sub(X0, self.T5, T1); f.sub(Y2, self.T6, T2); f.mul(T1, T2, T4)
                            f.sub(T3, T4, self.RW[1])
                            f.sub(self.AREA, self.RW[0], T1)
                            f.sub(T1, self.RW[1], self.RW[2])
                            # gradientes de color (4 canales, aunque ncomp<4)
                            for c in range(4):
                                f.sub(self.CV[1][c], self.CV[0][c], T1)
                                f.sub(self.CV[2][c], self.CV[0][c], T2)
                                f.mul(self.EX[1], T1, T3)
                                f.mul(self.EX[2], T2, T4)
                                f.add(T3, T4, self.T5)
                                f.mul(self.T5, self.INVA, self.GX[c])
                                f.mul(self.EY[1], T1, T3)
                                f.mul(self.EY[2], T2, T4)
                                f.add(T3, T4, self.T5)
                                f.mul(self.T5, self.INVA, self.GY[c])
                            # color inicial de la fila (diferencias sin escalar
                            # guardadas en P_TMP/P_TMP2)
                            for c in range(4):
                                f.mul(self.P_TMP, self.GX[c], T3)
                                f.mul(self.P_TMP2, self.GY[c], T4)
                                f.add(T3, T4, self.T5)
                                f.add(self.T5, self.CV[0][c], self.RCOL[c])
                            # índice de píxel inicial en el fb
                            # offpix = 4*(YMIN*W + XMIN)
                            TW = self.TMP_A
                            b.clear(TW)
                            cnt = self.TMP_B
                            b.clear(cnt); cpb(b, self.YMIN, cnt, T[41])
                            def fila_off():
                                b.clear(T[45]); cpb(b, self.PW_PX, T[45], T[41])
                                def addw():
                                    b.add(TW, 1); b.sub(T[45], 1)
                                b.while_(T[45], addw)
                                b.sub(cnt, 1)
                            b.while_(cnt, fila_off)
                            b.clear(cnt); cpb(b, self.XMIN, cnt, T[41])
                            def addx():
                                b.add(TW, 1); b.sub(cnt, 1)
                            b.while_(cnt, addx)
                            # TW *=4
                            offv = self.TMP_C
                            b.clear(offv)
                            k4 = T[46]; b.clear(k4); b.set(k4, 4)
                            def cuatro_off():
                                b.clear(T[45]); cpb(b, TW, T[45], T[41])
                                def addt():
                                    b.add(offv, 1); b.sub(T[45], 1)
                                b.while_(T[45], addt)
                                b.sub(k4, 1)
                            b.while_(k4, cuatro_off)
                            # FB_IDX = FB_OFF + slotoff + offv
                            self._fijar_const_celda(self.FB_IDX, MALLA_PDF_FB_OFF)
                            # sumar slotoff (normalmente 0)
                            b.clear(T[45]); cpb(b, self.FB_SLOTO, T[45], T[41])
                            def addslot():
                                b.add(self.FB_IDX, 1); b.sub(T[45], 1)
                            b.while_(T[45], addslot)
                            b.clear(T[45]); cpb(b, offv, T[45], T[41])
                            def addoff():
                                b.add(self.FB_IDX, 1); b.sub(T[45], 1)
                            b.while_(T[45], addoff)
                            # bucle de filas
                            YCNT = self.YCNT
                            b.clear(YCNT); cpb(b, self.WCNT, YCNT, T[41])
                            def fila():
                                # copiar estado de fila a actuales
                                for j in range(3):
                                    f.copy(self.RW[j], self.WV[j])
                                for j in range(4):
                                    f.copy(self.RCOL[j], self.COL[j])
                                XCNT = self.XCNT
                                b.clear(XCNT); cpb(b, self.WID, XCNT, T[41])
                                def pixel():
                                    # dentro si los signos de WV[0..2] son 0
                                    FL = self.TMP_D
                                    b.clear(FL)
                                    for j in range(3):
                                        b.clear(T[47])
                                        self._lt_cells(self.WV[j] + 7, self.S_8, T[47])
                                        cpb(b, T[47], FL, T[48])
                                    b.sub(FL, 3)
                                    b.clear(self.INSIDE)
                                    f._not01(FL, self.INSIDE)
                                    b.clear(T[48]); cpb(b, self.INSIDE, T[48], T[49])
                                    def dentro():
                                        self._configurar_color_escritura()
                                        for ch in (self.BR, self.BG, self.BB):
                                            self._escribir_arena(self.FB_IDX, ch)
                                            b.add(self.FB_IDX, 1)
                                        self._escribir_arena(self.FB_IDX, self.S_255)
                                        b.add(self.FB_IDX, 1)
                                    b.if_(T[48], dentro)
                                    # si no dentro: avanzar4
                                    b.clear(T[48]); f._not01(self.INSIDE, T[48])
                                    def fuera():
                                        b.add(self.FB_IDX, 4)
                                    b.if_(T[48], fuera)
                                    # paso horizontal
                                    for j in range(3):
                                        f.add(self.WV[j], self.EX[j], self.WV[j])
                                    for j in range(4):
                                        f.add(self.COL[j], self.GX[j], self.COL[j])
                                    b.sub(XCNT, 1)
                                b.while_(XCNT, pixel)
                                # saltar el resto de la fila de página
                                b.clear(T[45]); cpb(b, self.ROW_PAD, T[45], T[41])
                                def avanza_pad():
                                    b.add(self.FB_IDX, 1); b.sub(T[45], 1)
                                b.while_(T[45], avanza_pad)
                                # paso vertical
                                for j in range(3):
                                    f.add(self.RW[j], self.EY[j], self.RW[j])
                                for j in range(4):
                                    f.add(self.RCOL[j], self.GY[j], self.RCOL[j])
                                b.sub(YCNT, 1)
                            b.while_(YCNT, fila)
                        # válido si XMIN < XEND y YMIN < YEND.
                        # Se recalcula aquí porque celda_a_fijo() usa T[43]
                        # como temporal al construir PFX/PFY.
                        b.clear(T[40]); self._lt_cells(self.XMIN, self.XEND, T[40])
                        b.clear(T[42]); self._lt_cells(self.YMIN, self.YEND, T[42])
                        b.clear(T[43]); f._and01(T[40], T[42], T[43])
                        b.if_(T[43], triangulo_valido)
                    b.if_(T[31], area_nz)
                    b.sub(self.NLEFT, 1)
                b.while_(self.NLEFT, bucle_tri)
            b.if_(T[12], hay_tris)
        b.if_(T[10], hay_fb)

    # -- decodificación de tipos 4-7 --------------------------------------
    def _eq_small(self, cell, k, out):
        b = self.b
        b.clear(out)
        b.clear(self.TS[60])
        b.clear(self.TS[61])
        b.eq_char(cell, k, out, self.TS[60], self.TS[61])

    def _parar_si(self, cond_cell):
        """si cond!=0 -> CONT=0 (deja cond intacta)."""
        b = self.b
        T = self.TS
        b.clear(T[60]); cpb(b, cond_cell, T[60], T[61])
        def parar():
            b.clear(self.CONT_Q)
        b.if_(T[60], parar)

    # -- conversión signo/magnitud Q8.8 -> número Q16.16 de nibbles -------
    def cargar_num_sm(self, src_s, src_m, dst_num):
        """Runtime: dst_num = valor Q16.16 desde celda signo + magnitud Q8.8."""
        b = self.b
        f = self.f
        A = self.WC[90]; Q = self.WC[91]; FLAG = self.WC[93]
        TMP = self.WC[94]; TMP2 = self.WC[95]
        for i in range(8):
            b.clear(dst_num + i)
        b.clear(A); b.clear(TMP)
        b.copy(src_m, A, TMP)
        for k in range(2, 8):
            b.clear(dst_num + k)
            b.clear(Q)
            def paso(k=k):
                b.sub(A, 1)
                b.add(dst_num + k, 1)
                b.clear(FLAG); b.clear(TMP)
                b.eq_char(dst_num + k, 16, FLAG, TMP, TMP2)
                def wrap(k=k):
                    b.clear(dst_num + k)
                    b.add(Q, 1)
                b.if_(FLAG, wrap)
            b.while_(A, paso)
            b.clear(A); b.clear(TMP)
            b.copy(Q, A, TMP)
        b.clear(FLAG); b.clear(TMP)
        b.copy(src_s, FLAG, TMP)
        def negar():
            f.neg(dst_num, dst_num)
        b.if_(FLAG, negar)

    # -- decodificación de puntos/colores sueltos (tipos 6 y 7) ----------
    def _guardar_coords(self, rec_base):
        """Lee un par (x,y) del stream y lo empaqueta en rec_base."""
        b = self.b
        f = self.f
        self._limpiar_rec(rec_base)
        self.leer_bits_num(self.BITS_C, self.U)
        self.leer_bits_num(self.BITS_C, self.V)
        f.mul(self.U, self.AX, self.T1)
        f.mul(self.V, self.BX, self.T2)
        f.add(self.T1, self.T2, self.T3)
        f.add(self.T3, self.CX, self.VX)
        f.mul(self.U, self.AY, self.T1)
        f.mul(self.V, self.BY, self.T2)
        f.add(self.T1, self.T2, self.T3)
        f.add(self.T3, self.CY, self.VY)
        self._pack_coord(self.VX, rec_base)
        self._pack_coord(self.VY, rec_base + 7)

    def _saltar_coords(self):
        """Consume 2*BitsPerCoordinate bits sin decodificarlos."""
        b = self.b
        T = self.TS
        for _ in range(2):
            cnt = T[40]; bit = T[41]
            b.clear(cnt); cpb(b, self.BITS_C, cnt, T[42])
            def paso():
                self.leer_bit(bit)
                b.sub(cnt, 1)
            b.while_(cnt, paso)

    def _leer_color_comp_arena(self, ptr_cell, c):
        """Lee un componente de color y escribe sus 2 nibbles en arena[ptr]."""
        b = self.b
        f = self.f
        self.leer_bits_num(self.BITS_K, self.RAW)
        f.mul(self.RAW, self.CA[c], self.T1)
        f.add(self.T1, self.CB[c], self.T2)
        f.add(self.T2, self.C_HALF, self.T2)
        f.limitar(self.T2, self.C_ZERO, self.C_255, self.T3)
        self._escribir_arena(ptr_cell, self.T3 + 4)
        b.add(ptr_cell, 1)
        self._escribir_arena(ptr_cell, self.T3 + 5)
        b.add(ptr_cell, 1)

    def _empaquetar_nodo(self, attrs):
        """Convierte 6 números Q16.16 (x,y,r,g,b,a) a registro en VRX."""
        b = self.b
        f = self.f
        T = self.TS
        self._limpiar_rec(self.VRX)
        self._pack_coord(attrs[0], self.VRX)
        self._pack_coord(attrs[1], self.VRX + 7)
        for c in range(4):
            f.add(attrs[2 + c], self.C_HALF, self.T1)
            f.limitar(self.T1, self.C_ZERO, self.C_255, self.T2)
            dst0 = self.VRX + 14 + 2 * c
            dst1 = dst0 + 1
            b.clear(dst0); cpb(b, self.T2 + 4, dst0, T[44])
            b.clear(dst1); cpb(b, self.T2 + 5, dst1, T[44])

    def _teselar_parche67(self):
        """Bilineal 4x4 a partir de las 4 esquinas en NEWC_CBASE."""
        b = self.b
        f = self.f
        T = self.TS
        WC = self.WC
        # Cargar las cuatro esquinas de NEWC_CBASE en números Q16.16.
        for j in range(4):
            ptr = WC[118]
            self._fijar_const_celda(ptr, self.NEWC_CBASE + j * MALLA_VSTRIDE)
            self._leer_registro_arena(ptr, self.VRX)
            self._cargar_vertice_en_nums(
                self.VRX, self.PXN[j], self.PYN[j], self.PCN[j])
        A = [self.PXN[0], self.PYN[0]] + list(self.PCN[0])
        B = [self.PXN[1], self.PYN[1]] + list(self.PCN[1])
        C = [self.PXN[2], self.PYN[2]] + list(self.PCN[2])
        D = [self.PXN[3], self.PYN[3]] + list(self.PCN[3])
        # Conjuntos de 6 atributos reutilizando números ya existentes.
        L = [self.XV[0], self.YV[0]] + list(self.CV[0])
        R = [self.XV[1], self.YV[1]] + list(self.CV[1])
        SL = [self.XV[2], self.YV[2]] + list(self.CV[2])
        SR = [self.GX[0], self.GX[1], self.GX[2], self.GX[3],
              self.RW[0], self.RW[1]]
        P = [self.GY[0], self.GY[1], self.GY[2], self.GY[3],
             self.RW[2], self.EX[0]]
        SP = [self.EX[1], self.EX[2], self.EY[0], self.EY[1],
              self.EY[2], self.PFX]
        # L=A+0.25*(D-A), R=B+0.25*(C-B), pasos verticales.
        for k in range(6):
            f.copy(A[k], L[k])
            f.copy(B[k], R[k])
            f.sub(D[k], A[k], self.T1)
            f.mul(self.T1, self.C_Q125, SL[k])
            f.sub(C[k], B[k], self.T1)
            f.mul(self.T1, self.C_Q125, SR[k])
        # Generar rejilla (NG+1)x(NG+1) de registros empaquetados.
        NG = 8
        TC_IY, TC_IX, TC_NP = WC[100], WC[101], WC[102]
        self._fijar_const_celda(TC_NP, self.NODE_BASE)
        b.clear(TC_IY); b.set(TC_IY, NG + 1)
        def fila():
            for k in range(6):
                f.copy(L[k], P[k])
                f.sub(R[k], L[k], self.T1)
                f.mul(self.T1, self.C_Q125, SP[k])
            b.clear(TC_IX); b.set(TC_IX, NG + 1)
            def col():
                self._empaquetar_nodo(P)
                self._copiar_rec_a_arena(self.VRX, TC_NP)
                for k in range(6):
                    f.add(P[k], SP[k], P[k])
                b.sub(TC_IX, 1)
            b.while_(TC_IX, col)
            for k in range(6):
                f.add(L[k], SL[k], L[k])
                f.add(R[k], SR[k], R[k])
            b.sub(TC_IY, 1)
        b.while_(TC_IY, fila)
        # Emitir dos triángulos por celda de la rejilla.
        TC_ROWA, TC_ROWB, TC_PTR = WC[109], WC[110], WC[103]
        TMP = WC[112]
        self._fijar_const_celda(TC_ROWA, self.NODE_BASE)
        self._fijar_const_celda(TC_ROWB, self.NODE_BASE + (NG + 1) * MALLA_VSTRIDE)
        b.clear(TC_IY); b.set(TC_IY, NG)
        def fila_tri():
            b.clear(TC_IX); b.set(TC_IX, NG)
            def celda():
                b.clear(TC_PTR); b.clear(TMP)
                b.copy(TC_ROWA, TC_PTR, TMP)
                self._leer_registro_arena(TC_PTR, self.VRA)
                self._leer_registro_arena(TC_PTR, self.VRB)
                b.clear(TC_PTR); b.clear(TMP)
                b.copy(TC_ROWB, TC_PTR, TMP)
                self._leer_registro_arena(TC_PTR, self.VRC)
                self._leer_registro_arena(TC_PTR, self.VRX)
                self.agregar_triangulo(self.VRA, self.VRB, self.VRC)
                self.agregar_triangulo(self.VRC, self.VRX, self.VRB)
                b.add(TC_ROWA, MALLA_VSTRIDE)
                b.add(TC_ROWB, MALLA_VSTRIDE)
                b.sub(TC_IX, 1)
            b.while_(TC_IX, celda)
            b.add(TC_ROWA, MALLA_VSTRIDE)
            b.add(TC_ROWB, MALLA_VSTRIDE)
            b.sub(TC_IY, 1)
        b.while_(TC_IY, fila_tri)

    def emitir_tipo6_7(self):
        b = self.b
        f = self.f
        T = self.TS
        WC = self.WC
        CONT = WC[82]; self.P_CONT = CONT
        P_PREV = WC[81]
        P_NPTS = WC[83]; P_IDX = WC[84]; P_CNT = WC[85]
        P_SEL = WC[86]; P_CPTR = WC[87]; P_JCNT = WC[88]
        P_VALID = WC[89]; P_F0 = WC[96]
        self.P_PREV = P_PREV
        self.P_VALID = P_VALID
        b.clear(P_PREV)
        b.clear(P_VALID)
        b.clear(CONT); b.set(CONT, 1)

        def copiar_esquina(src_c, dst_c):
            ps = WC[113]; pd = WC[114]
            self._fijar_const_celda(ps, self.PREVC_CBASE + src_c * MALLA_VSTRIDE)
            self._fijar_const_celda(pd, self.NEWC_CBASE + dst_c * MALLA_VSTRIDE)
            n22 = WC[115]
            b.clear(n22); b.add(n22, MALLA_VSTRIDE)
            self._copiar_registro_arena(ps, pd, n22, T[62])

        def bucle():
            b.clear(T[30]); cpb(b, self.SRC_EOF, T[30], T[31])
            cpb(b, self.OVERFLOW, T[30], T[31])
            b.clear(T[32]); cpb(b, T[30], T[32], T[33])
            def parar():
                b.clear(CONT)
            b.if_(T[32], parar)
            b.clear(T[34]); f._not01(T[30], T[34])
            def cuerpo():
                self.leer_bits_scalar(self.BITS_F, self.FLAG)
                b.clear(T[35]); f._not01(self.SRC_EOF, T[35])
                def con_flag():
                    self._eq_small(self.FLAG, 0, P_F0)
                    # npts = 12 o 16
                    b.clear(P_NPTS); b.set(P_NPTS, 12)
                    self._eq_small(self.TIPO, 7, T[36])
                    def es16():
                        b.clear(P_NPTS); b.set(P_NPTS, 16)
                    b.if_(T[36], es16)
                    # idx inicio = 0 si flag0, si no 4
                    b.clear(P_IDX)
                    b.clear(T[37]); f._not01(P_F0, T[37])
                    def ini4():
                        b.set(P_IDX, 4)
                    b.if_(T[37], ini4)
                    # contador de puntos = npts - idx
                    b.clear(P_CNT); cpb(b, P_NPTS, P_CNT, T[38])
                    tmpc = WC[116]; b.clear(tmpc); cpb(b, P_IDX, tmpc, T[38])
                    def resta_pt():
                        b.sub(P_CNT, 1); b.sub(tmpc, 1)
                    b.while_(tmpc, resta_pt)
                    # color ptr / numero de colores a leer
                    b.clear(P_CPTR)
                    self._fijar_const_celda(P_CPTR, self.NEWC_CBASE + 14)
                    b.clear(P_JCNT); b.set(P_JCNT, 4)
                    b.clear(T[37]); f._not01(P_F0, T[37])
                    def ini_col2():
                        b.add(P_CPTR, 2 * MALLA_VSTRIDE)
                        b.clear(P_JCNT); b.set(P_JCNT, 2)
                    b.if_(T[37], ini_col2)
                    # --- leer/desechar puntos ---
                    def punto():
                        b.clear(P_SEL)
                        for k, val in ((0, 1), (3, 2), (6, 3), (9, 4)):
                            self._eq_small(P_IDX, k, T[55])
                            def pon(v=val):
                                b.clear(P_SEL); b.set(P_SEL, v)
                            b.if_(T[55], pon)
                        self._eq_small(P_SEL, 0, T[56])
                        b.clear(T[57]); f._not01(T[56], T[57])
                        def salta():
                            self._saltar_coords()
                        b.if_(T[56], salta)
                        def leep():
                            self._guardar_coords(self.VRX)
                            # CDST = NEWC_CBASE + (SEL-1)*22
                            CDST = WC[117]
                            self._fijar_const_celda(CDST, self.NEWC_CBASE)
                            cnt = WC[116]
                            b.clear(cnt); cpb(b, P_SEL, cnt, T[58])
                            b.sub(cnt, 1)
                            def add22():
                                b.add(CDST, MALLA_VSTRIDE)
                                b.sub(cnt, 1)
                            b.while_(cnt, add22)
                            self._copiar_rec_a_arena(self.VRX, CDST)
                        b.if_(T[57], leep)
                        b.add(P_IDX, 1)
                        b.sub(P_CNT, 1)
                    b.while_(P_CNT, punto)
                    # --- leer colores (0..3 o 2..3) ---
                    def color_j():
                        for c in range(4):
                            b.clear(T[50])
                            self._lt_cells(self._ts_const[c], self.NCOMP, T[50])
                            def haz(c=c):
                                self._leer_color_comp_arena(P_CPTR, c)
                            b.if_(T[50], haz)
                        # avanzar hasta el color de la siguiente esquina (+22)
                        b.clear(T[45]); b.add(T[45], 22)
                        b.clear(T[46]); cpb(b, self.NCOMP, T[46], T[47])
                        def dosmenos():
                            b.sub(T[45], 2); b.sub(T[46], 1)
                        b.while_(T[46], dosmenos)
                        def salta_col():
                            b.add(P_CPTR, 1); b.sub(T[45], 1)
                        b.while_(T[45], salta_col)
                        b.sub(P_JCNT, 1)
                    b.while_(P_JCNT, color_j)
                    # Si no hubo EOF, resolver reutilización y validar.
                    b.clear(T[59]); f._not01(self.SRC_EOF, T[59])
                    def sin_eof():
                        b.clear(P_VALID)
                        b.clear(T[57]); cpb(b, P_F0, T[57], T[58])
                        def alt0(): b.set(P_VALID, 1)
                        b.if_(T[57], alt0)
                        b.clear(T[60]); f._not01(P_F0, T[60])
                        def reuso():
                            b.clear(T[61]); cpb(b, P_PREV, T[61], T[62])
                            def con_prev():
                                for kf, (s0, s1) in ((1, (1, 2)), (2, (2, 3)),
                                                     (3, (3, 0))):
                                    self._eq_small(self.FLAG, kf, T[63])
                                    def haz(kf=kf, s0=s0, s1=s1):
                                        copiar_esquina(s0, 0)
                                        copiar_esquina(s1, 1)
                                        b.set(P_VALID, 1)
                                    b.if_(T[63], haz)
                            b.if_(T[61], con_prev)
                        b.if_(T[60], reuso)
                        # Si es válido, guardar NEWC en PREV y teselar.
                        def valido():
                            for j in range(4):
                                ps = WC[113]; pd = WC[114]
                                self._fijar_const_celda(
                                    ps, self.NEWC_CBASE + j * MALLA_VSTRIDE)
                                self._fijar_const_celda(
                                    pd, self.PREVC_CBASE + j * MALLA_VSTRIDE)
                                n22 = WC[115]
                                b.clear(n22); b.add(n22, MALLA_VSTRIDE)
                                self._copiar_registro_arena(ps, pd, n22, T[62])
                            b.clear(P_PREV); b.set(P_PREV, 1)
                            self._teselar_parche67()
                        b.if_(P_VALID, valido)
                    b.if_(T[59], sin_eof)
                b.if_(T[35], con_flag)
            b.if_(T[34], cuerpo)
        b.while_(CONT, bucle)

    def _copiar_rec(self, src, dst):
        self._copiar_celdas(src, dst, MALLA_VSTRIDE)

    def emitir_tipo4(self):
        b = self.b
        f = self.f
        T = self.TS
        # CONT_Q viva en WC[64]
        self.CONT_Q = self.WC[64]
        b.clear(self.CONT_Q); b.set(self.CONT_Q, 1)
        def bucle():
            # si EOF u OVERFLOW -> parar
            b.clear(T[30]); cpb(b, self.SRC_EOF, T[30], T[31])
            cpb(b, self.OVERFLOW, T[30], T[31])
            b.clear(T[32]); cpb(b, T[30], T[32], T[33])
            def parar():
                b.clear(self.CONT_Q)
            b.if_(T[32], parar)
            b.clear(T[34]); f._not01(T[30], T[34])
            def cuerpo():
                # leer flag
                self.leer_bits_scalar(self.BITS_F, self.FLAG)
                # primero: forzar flag=0
                b.clear(T[35]); cpb(b, self.PRIMERO, T[35], T[36])
                def limpia_primero():
                    b.clear(self.FLAG)
                    b.clear(self.PRIMERO)
                b.if_(T[35], limpia_primero)
                # decodificar vértice nuevo en VRX
                self._guardar_vertice(self.VRX)
                # comprobar EOF antes de decidir
                b.clear(T[37]); f._not01(self.SRC_EOF, T[37])
                def con_vertice():
                    # rama1: flag==1 y tiene_prev
                    b.clear(T[38]); self._eq_small(self.FLAG, 1, T[38])
                    b.clear(T[39]); cpb(b, self.TIENE_PREV, T[39], T[40])
                    b.clear(T[41]); f._and01(T[38], T[39], T[41])
                    def rama1():
                        self._copiar_rec(self.VRB, self.VRA)
                        self._copiar_rec(self.VRC, self.VRB)
                        self._copiar_rec(self.VRX, self.VRC)
                        b.clear(T[42]); f._not01(self.SRC_EOF, T[42])
                        def app():
                            self.agregar_triangulo(self.VRA, self.VRB, self.VRC)
                            b.clear(self.TIENE_PREV); b.set(self.TIENE_PREV, 1)
                        b.if_(T[42], app)
                    b.if_(T[41], rama1)
                    # rama2: flag==2 y tiene_prev
                    b.clear(T[38]); self._eq_small(self.FLAG, 2, T[38])
                    b.clear(T[41]); f._and01(T[38], T[39], T[41])
                    def rama2():
                        self._copiar_rec(self.VRC, self.VRB)
                        self._copiar_rec(self.VRX, self.VRC)
                        b.clear(T[42]); f._not01(self.SRC_EOF, T[42])
                        def app():
                            self.agregar_triangulo(self.VRA, self.VRB, self.VRC)
                            b.clear(self.TIENE_PREV); b.set(self.TIENE_PREV, 1)
                        b.if_(T[42], app)
                    b.if_(T[41], rama2)
                    # rama0: ni rama1 ni rama2
                    b.clear(T[38]); self._eq_small(self.FLAG, 1, T[38])
                    b.clear(T[43]); f._and01(T[38], T[39], T[43])
                    b.clear(T[38]); self._eq_small(self.FLAG, 2, T[38])
                    b.clear(T[44]); f._and01(T[38], T[39], T[44])
                    b.clear(T[45]); f._or01(T[43], T[44], T[45])
                    b.clear(T[46]); f._not01(T[45], T[46])
                    def rama0():
                        self._copiar_rec(self.VRX, self.VRA)
                        b.clear(self.TARGET); b.set(self.TARGET, 1)
                        cnt = self.WC[80]; b.clear(cnt); b.set(cnt, 2)
                        def extras():
                            # flag de los vértices 2 y 3 (ignorado)
                            self.leer_bits_scalar(self.BITS_F, T[48])
                            self._guardar_vertice(self.VRX)
                            # si EOF -> salir
                            b.clear(T[49]); f._not01(self.SRC_EOF, T[49])
                            b.clear(T[50]); cpb(b, self.TARGET, T[50], T[51])
                            b.clear(T[52]); self._eq_small(self.TARGET, 1, T[52])
                            def en1():
                                b.clear(T[53]); f._not01(self.SRC_EOF, T[53])
                                def cop():
                                    self._copiar_rec(self.VRX, self.VRB)
                                b.if_(T[53], cop)
                                b.clear(self.TARGET); b.set(self.TARGET, 2)
                            b.if_(T[52], en1)
                            b.clear(T[53]); f._not01(T[52], T[53])
                            def en2():
                                b.clear(T[54]); f._not01(self.SRC_EOF, T[54])
                                def cop():
                                    self._copiar_rec(self.VRX, self.VRC)
                                b.if_(T[54], cop)
                            b.if_(T[53], en2)
                            b.sub(cnt, 1)
                        b.while_(cnt, extras)
                        b.clear(T[42]); f._not01(self.SRC_EOF, T[42])
                        def app():
                            self.agregar_triangulo(self.VRA, self.VRB, self.VRC)
                            b.clear(self.TIENE_PREV); b.set(self.TIENE_PREV, 1)
                        b.if_(T[42], app)
                    b.if_(T[46], rama0)
                b.if_(T[37], con_vertice)
            b.if_(T[34], cuerpo)
        b.while_(self.CONT_Q, bucle)

    def _copiar_rec_a_arena(self, rec, ptr_cell):
        b = self.b
        T = self.TS
        for i in range(MALLA_VSTRIDE):
            self._escribir_arena(ptr_cell, rec + i)
            b.add(ptr_cell, 1)

    def emitir_tipo5(self):
        b = self.b
        f = self.f
        T = self.TS
        WC = self.WC
        CONT = WC[64]; self.CONT_Q = CONT
        HAVE = WC[65]; ABORT = WC[66]; VCNT = WC[67]; ROWCELLS = WC[68]
        # comprobar 2 <= VPR <= 1000
        ok = WC[69]
        b.clear(ok); b.set(ok, 1)
        b.clear(T[30]); self._lt_cells(self.VPR, self.S_2, T[30])
        def mal1(): b.clear(ok)
        b.if_(T[30], mal1)
        b.clear(T[30]); self._lt_cells(self.S['_1001'], self.VPR, T[30])
        def mal2(): b.clear(ok)
        b.if_(T[30], mal2)
        b.clear(CONT); cpb(b, ok, CONT, T[31])
        b.clear(HAVE)
        PREV_BASE = MALLA_PDF_AUX_OFF
        CUR_BASE = MALLA_PDF_AUX_OFF + 30000
        def bucle():
            b.clear(T[30]); cpb(b, self.SRC_EOF, T[30], T[31])
            cpb(b, self.OVERFLOW, T[30], T[31])
            b.clear(T[32]); cpb(b, T[30], T[32], T[33])
            def parar(): b.clear(CONT)
            b.if_(T[32], parar)
            b.clear(T[34]); f._not01(T[30], T[34])
            def cuerpo():
                # leer una fila de VPR vértices hacia CUR_BASE
                b.clear(CURPTR := WC[70])
                b.clear(self.CURPTR); self._fijar_const_celda(self.CURPTR, CUR_BASE)
                b.clear(ABORT)
                b.clear(VCNT); cpb(b, self.VPR, VCNT, T[35])
                def vloop():
                    # si VCNT==0 o ABORT parar
                    b.clear(T[36]); cpb(b, VCNT, T[36], T[37])
                    def hayv():
                        b.clear(T[38]); cpb(b, ABORT, T[38], T[39])
                        def noabort():
                            self._guardar_vertice(self.VRX)
                            b.clear(T[40]); f._not01(self.SRC_EOF, T[40])
                            def guarda():
                                self._copiar_rec_a_arena(self.VRX, self.CURPTR)
                            b.if_(T[40], guarda)
                            b.clear(T[40]); f._not01(self.SRC_EOF, T[40])
                            b.clear(T[41]); f._not01(T[40], T[41])
                            def marca_abort(): b.set(ABORT, 1)
                            b.if_(T[41], marca_abort)
                        f._if_zero(ABORT, noabort)
                    b.if_(T[36], hayv)
                    b.sub(VCNT, 1)
                b.while_(VCNT, vloop)
                # si ABORT o EOF no procesar
                b.clear(T[42]); cpb(b, ABORT, T[42], T[43])
                cpb(b, self.SRC_EOF, T[42], T[43])
                b.clear(T[44]); f._not01(T[42], T[44])
                def fila_ok():
                    # si HAVE: triangulos entre prev y cur
                    b.clear(T[45]); cpb(b, HAVE, T[45], T[46])
                    def con_prev():
                        # punteros PP=prev, PC=cur
                        PP = WC[71]; PC = WC[72]
                        b.clear(PP); self._fijar_const_celda(PP, PREV_BASE)
                        b.clear(PC); self._fijar_const_celda(PC, CUR_BASE)
                        # cargar prev[0] en VRA, cur[0] en VRC
                        self._leer_registro_arena(PP, self.VRA)
                        self._leer_registro_arena(PC, self.VRC)
                        cnt = WC[73]; b.clear(cnt); cpb(b, self.VPR, cnt, T[47])
                        b.sub(cnt, 1)
                        def iloop():
                            b.clear(T[48]); cpb(b, cnt, T[48], T[49])
                            def hay_i():
                                self._leer_registro_arena(PP, self.VRB)
                                self._leer_registro_arena(PC, self.VRX)
                                self.agregar_triangulo(self.VRA, self.VRB, self.VRC)
                                self.agregar_triangulo(self.VRC, self.VRX, self.VRB)
                                self._copiar_rec(self.VRB, self.VRA)
                                self._copiar_rec(self.VRX, self.VRC)
                            b.if_(T[48], hay_i)
                            b.sub(cnt, 1)
                        b.while_(cnt, iloop)
                    b.if_(T[45], con_prev)
                    # copiar CUR -> PREV (ROWCELLS = VPR*22)
                    b.clear(ROWCELLS)
                    cnt = WC[74]; b.clear(cnt); cpb(b, self.VPR, cnt, T[47])
                    def mul22():
                        b.add(ROWCELLS, 22)
                        b.sub(cnt, 1)
                    b.while_(cnt, mul22)
                    IP = WC[75]; IC = WC[76]
                    b.clear(IP); self._fijar_const_celda(IP, PREV_BASE)
                    b.clear(IC); self._fijar_const_celda(IC, CUR_BASE)
                    cnt = WC[77]; b.clear(cnt); cpb(b, ROWCELLS, cnt, T[47])
                    tmp = WC[78]
                    def copia():
                        self._leer_arena(IC, tmp)
                        self._escribir_arena(IP, tmp)
                        b.add(IC, 1); b.add(IP, 1)
                        b.sub(cnt, 1)
                    b.while_(cnt, copia)
                    b.clear(HAVE); b.set(HAVE, 1)
                b.if_(T[44], fila_ok)
            b.if_(T[34], cuerpo)
        b.while_(CONT, bucle)
