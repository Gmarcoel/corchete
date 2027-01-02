"""Patrones de teselado (PatternType 1) sobre el pintor único.

La celda se traduce una vez a una lista de trazos normalizados y cada figura la
repite sobre el lienzo, recortada por ella: lo que la celda no pinta deja ver el
fondo y la matriz del patrón puede ser cualquiera.

  * `cel_ini`, `cel_byte` y `cel_fin` leen el contenido de la celda: caminos,
    color, trazo, recorte (W), q, Q y cm.  El resultado queda en un almacén
    propio, detrás de las tablas del pintor.
  * `pinta_celda` pinta con esa lista el camino guardado.

Un patrón dentro de otro se ejecuta (ver `rejilla`); en la lista, para cuando no
se puede bajar más, queda como el color medio de su celda: ver `_abre_media`.

No se barre baldosa a baldosa: cada trazo se acumula en TODAS las visibles y se
barre una vez.  Una trama de miles de celdas cuesta sus aristas y un barrido, y
dos baldosas que se tocan suman su cobertura en el píxel que comparten, sin
costuras.  Si se solapan (BBox mayor que el paso, o un trazo que se sale) se
reparten en clases que no se pisan.

Coordenadas de la celda: el lado mayor del BBox mide 2**20 y su esquina está en
(B, B), el sesgo del pintor.  Las de pantalla, antes de sumar la baldosa, van en
1/65536 px con sesgo BQ.
"""
import tintas
import bajada
import pintor
from puro import ex, igual

UNO = 1 << 20           # lado mayor del BBox, y el 1 de los números leídos
BQ = 1 << 40
IB = 840 << 20          # sesgo de los índices de baldosa: múltiplo de 1..8
MAX_CLASES = 8          # por eje
MAX_PATRONES = bajada.MAX_PATRONES
MAX_NIVEL = 6           # W anidados dentro de la celda
MAX_EN_ORDEN = 1024     # baldosas pintadas de una en una: ver `_ordena`
MAX_EJECUTADAS = 100_000    # baldosas que se ejecutan una a una: ver `rejilla`
REPITE_JUSTAS = 256     # baldosas desde las que se dibuja un bloque y se copia,
REPITE_TODAS = 10_000   # si cae en píxeles enteros o aunque no: ver `_bloque`
MAX_PASOS = 64          # baldosas por lado del bloque
LADO_DENTRO = 24        # píxeles de la baldosa que se ejecuta dentro de otra
MAX_BALDOSAS = 1_000_000    # con más se amplía la celda: ver `_amplia`
FICHA = 20              # celdas por patrón y de cabecera por trazo
HIJO = 1 << 25          # color de un trazo: el medio del patrón color - HIJO
LADO_MEDIA = 64         # píxeles por lado para sacar el color medio de una celda
LADO_FONDO = 16         # celdas de menos píxeles: ver `_fondo_opaco`
TODOS = 1000            # niveles de mosaico dentro de mosaico que se saben enteros,
BASTAN = 6              # y los que hacen falta para fiarse del color medio
UN_PIXEL = 17 << 12     # la celda que no llega a un píxel, o por poco
OPACA = 252             # su opacidad media, más uno
CELDAS_ALMACEN = 400_000
PILA_Q = 16
MAX_OPERANDOS = 40


def _SM(*ns):
    return [n + c for n in ns for c in 'SM']


_PTS = ['JU0', 'JV0', 'JU1', 'JV1', 'JU2', 'JV2']
_CTM = ['JM%d' % i for i in range(6)]
_ARG = ['JA%d' % i for i in range(6)]
_ESTADO_Q = _SM(*_CTM) + ['JFC', 'JTC', 'JFE', 'JTE', 'JWD', 'JCAP', 'JUNI',
                          'JING', 'JDEP', 'JAF', 'JAT']
_COPIA = ('CLN', 'CX0', 'CY0', 'CX1', 'CY1')
_OTRO = [('CK' + n, n) for n in ('NS', 'INICIO', 'CUX', 'CUY', 'SUX', 'SUY',
                                 'ORI')]

CELDAS = [
    # entradas de cel_ini: patrón, PaintType, BBox y pasos (16 bits de fracción)
    'CELN', 'CPT', *_SM('CBA', 'CBB', 'CBC', 'CBD'), 'CSX', 'CSY',
    'BY',                               # entrada de cel_byte
    # JPIDE: cel_byte pide ayuda con un color.  1: buscar el espacio de nombre
    # (JNH, JNL), dejarlo en JRES (0 = no está) y llamar a cel_espacio.
    # 2: resolver en el espacio JRES las componentes JOn (byte) o JOnS, JOnI,
    # JOnC (signo, entero, centésimas), n = 0 la última; dejar R0 G0 B0 y
    # llamar a cel_color.
    # 3: buscar el /ExtGState de nombre (JNH, JNL); dejar en JAF y JAT las
    # opacidades que traiga y JOK = 0 si pide algo que la lista no sabe.
    # 4: buscar el patrón de nombre (JNH, JNL), dejarlo en CELH y llamar a
    # cel_hijo.
    *('JTP%d' % i for i in range(10)),      # CMYK a RGB
    'JPIDE', 'JAF', 'JAT', 'JALF', 'JNH', 'JNL', 'JRES',
    *['JO%d%s' % (i, s) for i in range(4) for s in ('', 'S', 'I', 'C')],
    'CELDIR',                           # salida de mira_celda
    # entradas de cel_matriz: /Matrix (signo, mantisa con 16 bits de fracción,
    # exponente decimal + 64), CTM inicial y escalas en diezmilésimas
    *['MP%d%s' % (i, s) for i in range(6) for s in 'SME'],
    *_SM(*['MD%d' % i for i in range(6)]), 'MEX', 'MEY',
    # y salida: celda a píxeles; 24 bits de fracción
    *_SM(*['CF%d' % i for i in range(6)]),
    'CELP', 'CTAB', 'JX0', 'JY0', 'JX1', 'JY1', 'JD', 'JBX', 'JBY',
    'JOK', 'JST', 'JTT', 'JTK', 'JTL', 'JNS', 'JNI', 'JNP', 'JNF', 'JN',
    'JNOM', 'JBL', 'JDL', 'JPAR', 'JQ', 'JRG', 'JCLIP', 'JFI', 'JTR', 'JFIN',
    'JOPC', 'JK', 'JTI', 'JSAL', 'JNW', 'JSP', 'JLIM', 'JPA', 'JPB', 'JOA',
    'JOB', 'JINV', 'JNC', 'JSUB', 'JMOD', 'JCOL', 'JRAI', 'JBIT', 'JANC',
    'JEXA', 'JEYA', 'JEXB', 'JEYB',     # caja del trazo en la celda
    *_SM(*_ARG), *_SM(*_CTM), *_SM(*_PTS),
    'JFC', 'JTC', 'JFE', 'JTE', 'JWD', 'JCAP', 'JUNI', 'JING', 'JDEP',
    # pintado
    *_SM('LA0', 'LA1', 'LA2', 'LA3', 'LAX', 'LAY', 'LBX', 'LBY', 'LCX', 'LCY'),
    'LOX', 'LOY', 'LSX', 'LSY', 'LRX', 'LRY', 'LDET', 'LDS', 'LVE', 'LAM', 'LCO',
    *['LG' + n for n in _COPIA], 'LGNIVEL', 'LNIV',
    'LOPA', 'LGRU', 'LMOD', 'LMSK',
    'LFIN', 'LP', 'LKX', 'LKY', 'LQX', 'LQY', 'LCI', 'LCJ', 'LDI', 'LDJ',
    'LMX', 'LMY', 'LTI', 'LNS', 'LDE', 'LFA', 'LLI', 'LNL', 'LMAS',
    'LX0', 'LY0', 'LX1', 'LY1', 'LFX0', 'LFY0', 'LFX1', 'LFY1',
    'LI', 'LJ', 'LI0', 'LI1', 'LJ0', 'LJ1', 'LTX', 'LTY', 'LSU', 'LVISTO', 'LHON',
    'LUA', 'LUB', 'LVA', 'LVB', 'LK', 'LPX', 'LPY',
    # el bloque que se copia (ZBM 1 pedido, 2 abierto), su periodo, el recorte de
    # la figura y por dónde va la copia
    'ZBM', 'ZBX', 'ZBY', 'ZBE', 'ZBS', 'ZBN', 'ZBD', 'ZBB', 'ZBL', 'ZBJ',
    'ZBU', 'ZBV', 'ZBXE', 'ZBYE', 'ZBF', *['ZC' + n for n in _COPIA],
    # por si hay que deshacerlo: todas las baldosas, y que se mezclan con el fondo
    'ZBQ0', 'ZBQ1', 'ZBQ2', 'ZBQ3', 'ZBR',
    'LHEC',                             # la figura ya está: `mascara_trazo`
    'LOI', 'LOJ', 'LVAR',               # orden de las baldosas: ver `_ordena`
    # colores medios: patrones que hay, hijo encontrado, si falta alguno, por
    # cuál va y qué se está pintando; la caja y las sumas
    'CKA', *[a for a, _ in _OTRO],
    'CELM', 'CELH', 'JHIJ', 'JCONH', 'JFALTA', 'LCALA', 'LME', 'LQUE', 'LPRO', 'LMS', 'LMR', 'LMG', 'LMB', 'LMA',
]
CELDAS += bajada.CELDAS
CELDAS += ['LRELLENO'] * (len(CELDAS) % 2)


def _cod(op):
    n = 0
    for ch in op:
        n = n * 256 + ord(ch)
    return n


class Pintor(bajada.Bajada, pintor.Pintor):
    FICHA, HIJO = FICHA, HIJO

    def __init__(self, *a, otras=(), celdas_almacen=CELDAS_ALMACEN, **k):
        super().__init__(*a, otras=list(otras) + CELDAS, **k)
        self.CEL = self.FIN                             # fichas y trazos
        self.CELFIN = self.CEL + celdas_almacen
        self.CEO = self.CELFIN                          # operandos
        self.CEQ = self.CEO + 2 * MAX_OPERANDOS         # pila q/Q
        self.CES = self.CEQ + PILA_Q * len(_ESTADO_Q)   # tramos por partir
        self.CEB = self.CES + 5 * 12                    # el BBox en pantalla
        self.CEV = self.CEB + 5 * 4                     # niveles de recorte
        self.CEM = self.CEV + 5 * (MAX_NIVEL + 2)       # ver `_abre_media`
        self.BJA = self.CEM + 8
        self.FIN = self.BJA + bajada.TOTAL
        # la segunda lista del pintor (guiones) está libre mientras se rellena:
        # delante va cada baldosa de un trazo y detrás el trazo en pantalla
        self.MITAD = self.max_seg // 2
        self.REL = self.SEG2 + 5 * self.MITAD

    def inicia_pagina(self):
        super().inicia_pagina()
        self.e.pon('CELP', self.CEL + MAX_PATRONES * FICHA)
        self.e.pon('CELM', 0)
        self.e.pon('JHIJ', 0)
        self.e.pon('ZBM', 0)

    # --- aritmética con signo: suma en P - N y luego se reparte ---
    def _c(self, n):
        return getattr(self.e, n)

    def _cero_sn(self):
        self.e.pon('P', 0)
        self.e.pon('N', 0)

    def _suma_sn(self, signo, v):
        e = self.e
        e.pon('T', v)
        e.si(ex(signo) % 2, lambda: e.pon('N', e.N + e.T),
             lambda: e.pon('P', e.P + e.T))

    def _producto(self, a, b_):
        self._suma_sn(self._c(a + 'S') + self._c(b_ + 'S'),
                      self._c(a + 'M') * self._c(b_ + 'M'))

    def _sm_de_sn(self, d, div=1):
        """dS, dM = (P - N) / div"""
        e = self.e
        e.pon(d + 'S', e.P < e.N)
        self._distancia('T', e.P, e.N)
        e.pon(d + 'M', e.T if div == 1 else (e.T + div // 2) // div)

    def _sesgada_de_sn(self, d, sesgo, div, suelo=False):
        """d = sesgo + (P - N) / div, hacia cero o hacia abajo"""
        e = self.e
        self._distancia('T', e.P, e.N)
        if suelo:
            e.si(e.P < e.N, lambda: e.pon('T', e.T + div - 1))
        e.pon('T', e.T // div)
        e.si(e.P < e.N, lambda: e.pon(d, ex(sesgo) - e.T),
             lambda: e.pon(d, e.T + sesgo))

    def _distancia(self, d, a, b_):
        e = self.e
        e.si(ex(a) < b_, lambda: e.pon(d, ex(b_) - a),
             lambda: e.pon(d, ex(a) - b_))

    def _raiz_entera(self, bits):
        """JRAI = parte entera de la raíz de JRAI (de hasta 2*bits bits)"""
        e = self.e
        e.pon('U', e.JRAI)
        e.pon('JRAI', 0)
        e.pon('JBIT', 1 << (bits - 1))

        def paso():
            e.pon('T', e.JRAI + e.JBIT)
            e.si(e.T * e.T <= e.U, lambda: e.pon('JRAI', e.T))
            e.pon('JBIT', e.JBIT // 2)
        e.mientras(e.JBIT, paso)

    # --- lectura de la celda ---
    def cel_vacia(self):
        """Ficha en blanco para el patrón CELN, que se va a leer"""
        e = self.e
        e.pon('CTAB', e.CELN * FICHA + self.CEL)
        for k in range(16):
            e.escribe(e.CTAB + k, 0)
        self._max('CELM', e.CELM, e.CELN + 1)

    def cel_ini(self):
        """Empieza el patrón CELN; el camino de la página queda apartado."""
        e = self.e
        e.pon('CTAB', e.CELN * FICHA + self.CEL)
        for d, s in (('JX0', 'CBA'), ('JY0', 'CBB'), ('JX1', 'CBC'),
                     ('JY1', 'CBD')):
            m = self._c(s + 'M')
            e.si(self._c(s + 'S'), lambda d=d, m=m: e.pon(d, ex(BQ) - m),
                 lambda d=d, m=m: e.pon(d, m + BQ))
        e.pon('JX1', e.JX1 - e.JX0)
        e.pon('JY1', e.JY1 - e.JY0)
        self._max('JD', e.JX1, e.JY1)
        e.pon('JOK', (0 < e.JX1) * (0 < e.JY1))
        e.si(igual(e.JD, 0), lambda: e.pon('JD', 1))
        e.si(igual(e.CSX, 0), lambda: e.pon('CSX', e.JX1))
        e.si(igual(e.CSY, 0), lambda: e.pon('CSY', e.JY1))
        e.pon('JBX', e.JX1 * UNO // e.JD)
        e.pon('JBY', e.JY1 * UNO // e.JD)
        for k, v in enumerate((0, e.CELP, e.CELP, e.JX0, e.JY0, e.JD,
                               e.CSX * UNO // e.JD, e.CSY * UNO // e.JD,
                               e.JBX, e.JBY)):
            e.escribe(e.CTAB + k, v)
        self.baja_apunta()
        for k, v in enumerate((e.CPT, e.CSX, e.CSY), 12):
            e.escribe(e.CTAB + k, v)
        # el de una letra ya está detrás de otro apartado: la celda, detrás
        e.pon('CKA', e.APART)

        def detras():
            for a, c in _OTRO:
                e.pon(a, self._c(c))
            e.pon('ORI', e.NS * 5 + e.ORI)
            self.nuevo_camino()
        e.si(e.CKA, detras, self._aparta)
        for i, n in enumerate(_CTM):
            e.pon(n + 'S', 0)
            e.pon(n + 'M', UNO if i in (0, 3) else 0)
        e.pon('JWD', 1 << 16)
        e.pon('JING', 1000)
        e.pon('JAF', 255)
        e.pon('JAT', 255)
        for n in ('JFC', 'JTC', 'JFE', 'JTE', 'JCAP', 'JUNI', 'JDEP', 'JST',
                  'JTT', 'JN', 'JNOM', 'JQ', 'JCLIP', 'JPIDE', 'JCONH',
                  'JFALTA'):
            e.pon(n, 0)

    def cel_fin(self):
        """Cierra la ficha; queda válida si se pudo apuntar toda la celda."""
        e = self.e
        e.escribe(e.CTAB, e.JOK * (1 - e.JCONH))
        # niveles que se saben enteros: ver `hijo`
        e.escribe(e.CTAB + 15, e.JOK * igual(e.JFALTA, 0) * TODOS)
        e.escribe(e.CTAB + 2, e.CELP)
        e.si(e.CKA, lambda: [e.pon(c, self._c(a)) for a, c in _OTRO],
             self._repone)

    def cel_byte(self):
        """Un byte (BY) del contenido de la celda; tras el último, un espacio"""
        e = self.e

        def comentario():
            e.si(igual(e.BY, 10) + igual(e.BY, 13), lambda: e.pon('JST', 0))

        def cadena():
            def suelto():
                e.si(igual(e.BY, 40), lambda: e.pon('JPAR', e.JPAR + 1))
                e.si(igual(e.BY, 41), lambda: e.pon('JPAR', e.JPAR - 1))
                e.si(igual(e.JPAR, 0), lambda: e.pon('JST', 0))
            e.si(e.JTL, lambda: e.pon('JTL', 0),
                 lambda: e.si(igual(e.BY, 92), lambda: e.pon('JTL', 1), suelto))

        def hexadecimal():
            # `<<` abre un diccionario: lo de dentro se lee como lo demás
            e.si(igual(e.BY, 62) + igual(e.BY, 60) * e.JTL,
                 lambda: e.pon('JST', 0))
            e.pon('JTL', 0)

        def imagen():
            """Datos de una imagen en línea, hasta un EI suelto"""
            e.si(e.JBL * igual(e.JTK, (32 << 16) + _cod('EI')),
                 lambda: e.pon('JST', 0))
            e.si(e.JBL, lambda: e.pon('BY', 32))
            e.pon('JTK', e.JTK % (1 << 16) * 256 + e.BY)

        e.pon('JBL', e.BY < 33)
        e.pon('JMOD', e.JST)
        e.si(igual(e.JMOD, 0), self._byte_normal)
        for k, f in enumerate((comentario, cadena, hexadecimal, imagen), 1):
            e.si(igual(e.JMOD, k), f)

    def _byte_normal(self):
        e = self.e
        e.pon('JDL', 0)
        for ch in b'()<>[]{}/%':
            e.si(igual(e.BY, ch), lambda: e.pon('JDL', 1))

        def separa():
            e.si(igual(e.JTT, 1), self._apila_numero)
            e.si(igual(e.JTT, 3), lambda: e.pon('JNOM', 1))
            e.pon('JNW', igual(e.JTT, 2))
            e.pon('JTT', 0)
            e.si(e.JNW, self._operador)

            def abre():
                e.pon('JTL', 0)
                e.si(igual(e.BY, 47), lambda: (
                    e.pon('JTT', 3), e.pon('JNH', 0), e.pon('JNL', 0)))
                e.si(igual(e.BY, 37), lambda: e.pon('JST', 1))
                e.si(igual(e.BY, 40), lambda: (e.pon('JST', 2), e.pon('JPAR', 1)))
                e.si(igual(e.BY, 60), lambda: (e.pon('JST', 3), e.pon('JTL', 1)))
            e.si(e.JDL, abre)

        def sigue():
            def nuevo():
                e.pon('JTT', 2)
                e.pon('JTK', 0)
                e.pon('JTL', 0)
                e.si((42 < e.BY) * (e.BY < 58) * (1 - igual(e.BY, 44)),
                     lambda: e.pon('JTT', 1))
                e.pon('JNS', 0)
                e.pon('JNI', 0)
                e.pon('JNP', 1)
                e.pon('JNF', 0)
            e.si(igual(e.JTT, 0), nuevo)

            def numero():
                e.si(igual(e.BY, 45), lambda: e.pon('JNS', 1))
                e.si(igual(e.BY, 46), lambda: e.pon('JNF', 1))

                def cifra():
                    def mas():
                        e.pon('JNI', e.JNI * 10 + e.BY - 48)
                        e.si(e.JNF, lambda: e.pon('JNP', e.JNP * 10))
                    e.si(e.JNF, lambda: e.si(e.JNP < 1000000, mas),
                         lambda: e.si(e.JNI < 1000000, mas))
                e.si((47 < e.BY) * (e.BY < 58), cifra)

            def palabra():
                e.pon('JTL', e.JTL + 1)
                e.si(e.JTL < 4, lambda: e.pon('JTK', e.JTK * 256 + e.BY),
                     lambda: e.pon('JTK', 0))

            def nombre():
                # el mismo resumen con el que se buscan los recursos
                e.pon('JNH', e.JNH * 257 + e.BY)
                e.pon('JNL', e.JNL + 1)
            for k, f in enumerate((numero, palabra, nombre), 1):
                e.si(igual(e.JTT, k), f)
        e.si(e.JBL + e.JDL, separa, sigue)

    def _apila_numero(self):
        e = self.e

        def cabe():
            e.escribe(e.JN * 2 + self.CEO, e.JNS)
            e.escribe(e.JN * 2 + (self.CEO + 1),
                      (e.JNI * UNO + e.JNP // 2) // e.JNP)
            e.pon('JN', e.JN + 1)
        e.si(e.JN < MAX_OPERANDOS, cabe)

    def _operador(self):
        """Ejecuta el operador JTK con los operandos apilados."""
        e = self.e

        def es(*ops):
            s = igual(e.JTK, _cod(ops[0]))
            for o in ops[1:]:
                s = s + igual(e.JTK, _cod(o))
            return s
        # los seis últimos operandos: JA5 es el de más arriba
        for i, n in enumerate(_ARG):
            e.pon(n + 'S', 0)
            e.pon(n + 'M', 0)
            e.si(ex(5 - i) < e.JN, lambda i=i, n=n: (
                e.pon('Q', (e.JN + i - 6) * 2 + self.CEO),
                e.pon(n + 'S', e.lee(e.Q)), e.pon(n + 'M', e.lee(e.Q + 1))))
        for n in ('JOPC', 'JFI', 'JTR'):
            e.pon(n, 0)

        def punto(k, i):
            """punto k = operandos i, i+1, con 16 bits de fracción"""
            for d, a in ((_PTS[2 * k], _ARG[i]), (_PTS[2 * k + 1], _ARG[i + 1])):
                e.pon(d + 'S', self._c(a + 'S'))
                e.pon(d + 'M', self._c(a + 'M') // 16)

        def suma(d, a, b_):
            self._cero_sn()
            for n in (a, b_):
                self._suma_sn(self._c(n + 'S'), self._c(n + 'M'))
            self._sm_de_sn(d, 16)

        def rectangulo():
            e.pon('JOPC', 5)
            punto(0, 2)
            suma('JU1', 'JA2', 'JA4')
            for s in 'SM':
                e.pon('JV1' + s, self._c('JV0' + s))
                e.pon('JU2' + s, self._c('JU1' + s))
            suma('JV2', 'JA3', 'JA5')

        for op, cod, ps in (('m', 1, [(0, 4)]), ('l', 2, [(0, 4)]),
                            ('c', 4, [(0, 0), (1, 2), (2, 4)]),
                            ('v', 6, [(1, 2), (2, 4)]),
                            ('y', 4, [(0, 2), (1, 4), (2, 4)])):
            e.si(es(op), lambda cod=cod, ps=ps: (
                e.pon('JOPC', cod), [punto(k, i) for k, i in ps]))
        e.si(es('re'), rectangulo)
        e.si(es('h', 's', 'b', 'b*'), lambda: e.pon('JOPC', 3))
        e.si(es('f', 'F', 'B', 'b'), lambda: e.pon('JFI', 1))
        e.si(es('f*', 'B*', 'b*'), lambda: e.pon('JFI', 2))
        e.si(es('S', 's', 'B', 'b', 'B*', 'b*'), lambda: e.pon('JTR', 1))
        e.si(es('W'), lambda: e.pon('JCLIP', 1))
        e.si(es('W*'), lambda: e.pon('JCLIP', 2))
        e.pon('JFIN', e.JFI + e.JTR + es('n'))
        e.si(e.JOPC, self._camino_celda)
        e.si(e.JFIN, self._apunta)

        # estado gráfico
        def guarda():
            for k, n in enumerate(_ESTADO_Q):
                e.escribe(e.JQ * len(_ESTADO_Q) + (self.CEQ + k), self._c(n))
            e.pon('JQ', e.JQ + 1)

        def recupera():
            e.pon('JQ', e.JQ - 1)
            for k, n in enumerate(_ESTADO_Q):
                e.pon(n, e.lee(e.JQ * len(_ESTADO_Q) + (self.CEQ + k)))
        e.si(es('q') * (e.JQ < PILA_Q), guarda)
        e.si(es('Q') * (0 < e.JQ), recupera)
        e.si(es('cm'), self._concatena)
        e.si(es('w'), lambda: e.pon('JWD', e.JA5M // 16))
        e.si(es('J'), lambda: e.pon('JCAP', e.JA5M // UNO))
        e.si(es('j'), lambda: e.pon('JUNI', e.JA5M // UNO))
        e.si(es('M'), lambda: e.pon('JING', e.JA5M * 100 // UNO))

        # color: JRG = de relleno, JNC = componentes
        e.pon('JRG', es('g', 'rg', 'k', 'sc', 'scn', 'cs'))
        e.pon('JNC', es('g', 'G') + es('rg', 'RG') * 3 + es('k', 'K') * 4)
        e.pon('JRES', 0)
        e.si(e.JNC, self.cel_espacio)
        e.pon('JK', es('sc', 'scn', 'SC', 'SCN'))

        def por_operandos():
            e.pon('JNC', e.JN)
            e.si(e.JRG, lambda: e.pon('JRES', e.JFE),
                 lambda: e.pon('JRES', e.JTE))
            # un patrón dentro de otro no cabe en esta lista: solo su media
            e.si(e.JNOM, lambda: (e.pon('JCONH', 1), e.pon('JFALTA', e.JFALTA + 1),
                                  e.pon('JPIDE', 4)))
        e.si(e.JK, por_operandos)
        e.si(e.JNC, self._componentes)
        e.si((0 < e.JRES) * (0 < e.JNC), lambda: e.pon('JPIDE', 2),
             lambda: e.si(igual(e.JNC, 1) + igual(e.JNC, 3) + igual(e.JNC, 4),
                          self._color))

        def espacio():
            for n in ('R0', 'G0', 'B0'):
                e.pon(n, 0)
            self.cel_color()
            e.pon('JPIDE', 1)
        e.si(es('cs', 'CS'), espacio)

        e.si(es('gs'), lambda: e.pon('JPIDE', 3))
        # lo que esta lista no sabe pintar: la celda se ejecuta
        e.si(es('Do', 'sh', 'ID', 'Tj', 'TJ', "'", '"')
             + es('d') * (1 < e.JN), lambda: e.pon('JOK', 0))

        e.pon('JN', 0)
        e.pon('JNOM', 0)
        e.si(es('ID'), lambda: (e.pon('JST', 4), e.pon('JTK', 0)))

    def cel_espacio(self):
        """El espacio de color de relleno (JRG) o trazo pasa a ser JRES."""
        e = self.e
        e.si(e.JRG, lambda: e.pon('JFE', e.JRES), lambda: e.pon('JTE', e.JRES))

    def cel_hijo(self):
        """El color de relleno (JRG) o trazo pasa a ser el medio de CELH."""
        e = self.e
        e.pon('JHIJ', 1)
        e.pon('JFALTA', e.JFALTA - 1)
        e.pon('JCOL', e.CELH + HIJO)
        e.si(e.JRG, lambda: e.pon('JFC', e.JCOL), lambda: e.pon('JTC', e.JCOL))

    def cel_color(self):
        """El color de relleno (JRG) o trazo pasa a ser R0 G0 B0."""
        e = self.e
        e.pon('JCOL', (e.B0 * 256 + e.G0) * 256 + e.R0)
        e.si(e.JRG, lambda: e.pon('JFC', e.JCOL), lambda: e.pon('JTC', e.JCOL))

    def _componentes(self):
        e = self.e
        for i in range(4):
            a, d = 'JA%d' % (5 - i), 'JO%d' % i
            m = self._c(a + 'M')
            e.pon(d + 'S', self._c(a + 'S'))
            e.pon(d + 'I', m // UNO)
            e.pon(d + 'C', m % UNO * 100 // UNO)
            e.pon(d, (m * 255 + UNO // 2) // UNO)
            e.si(ex(255) < self._c(d), lambda d=d: e.pon(d, 255))
            e.si(self._c(a + 'S'), lambda d=d: e.pon(d, 0))

    def _color(self):
        """Gris, RGB o CMYK de dispositivo, según JNC"""
        e = self.e
        for d, i in (('B0', 0), ('G0', 1), ('R0', 2)):
            e.pon(d, self._c('JO%d' % i))
        e.si(igual(e.JNC, 1), lambda: (e.pon('G0', e.B0), e.pon('R0', e.B0)))

        def cmyk():
            for i in range(4):
                e.pon('JTP%d' % (6 + i), self._c('JO%d' % (3 - i)))
            tintas.color(e, ['JTP%d' % (6 + i) for i in range(4)],
                         ('R0', 'G0', 'B0'), ['JTP%d' % i for i in range(6)])
        e.si(igual(e.JNC, 4), cmyk)
        self.cel_color()

    def _concatena(self):
        """cm: CTM = operandos · CTM"""
        e = self.e
        for col in range(3):
            for fila in range(2):
                self._cero_sn()
                self._producto(_CTM[fila], _ARG[2 * col])
                self._producto(_CTM[2 + fila], _ARG[2 * col + 1])
                d = _PTS[2 * col + fila]
                if col == 2:            # la traslación lleva 16 bits, no 20
                    m = _CTM[4 + fila]
                    self._suma_sn(self._c(m + 'S'), self._c(m + 'M') * (1 << 24))
                    self._sm_de_sn(d, 1 << 24)
                else:
                    self._sm_de_sn(d, UNO)
        for n, d in zip(_CTM, _PTS):
            for s in 'SM':
                e.pon(n + s, self._c(d + s))

    def _camino_celda(self):
        """Orden de camino JOPC con los puntos JU, JV de la celda"""
        e = self.e
        tope = self.B - pintor.MARGEN
        for k, q in enumerate('ABC'):
            for fila, c in enumerate('XY'):
                self._cero_sn()
                self._producto(_CTM[fila], _PTS[2 * k])
                self._producto(_CTM[2 + fila], _PTS[2 * k + 1])
                m = _CTM[4 + fila]
                self._suma_sn(self._c(m + 'S'), self._c(m + 'M') * UNO)
                self._sesgada_de_sn('U', BQ, UNO)
                e.pon('V', self._c('J%s0' % c))
                self._distancia('M', e.U, e.V)
                e.pon('M', (e.M * UNO + e.JD // 2) // e.JD)
                e.si(ex(tope) < e.M, lambda: e.pon('M', tope))
                d = 'B%s%s' % (c, q)
                e.si(e.U < e.V, lambda d=d: e.pon(d, self.B - e.M),
                     lambda d=d: e.pon(d, e.M + self.B))

        def con_el_actual():
            e.pon('BXA', e.CUX)
            e.pon('BYA', e.CUY)
            e.pon('JOPC', 4)
        e.si(igual(e.JOPC, 6), con_el_actual)
        e.pon('OP', e.JOPC)
        # aquí la unidad es muy fina: basta 1/8000 de la celda de error
        self._orden(finura=1024)

    # Cabecera de un trazo: siguiente, tipo (1 relleno, 2 trazo, 3 recorte),
    # regla, color (1<<24 = el de la página), segmentos, ancho, remate, unión,
    # inglete, nivel de recorte, caja, y si se sale del BBox.
    def _apunta(self):
        """Pasa el camino al almacén como relleno, trazo o recorte."""
        e = self.e
        self._cierre_implicito()
        e.pon('BASE', e.ORI)
        for n in ('MNX', 'MNY'):
            e.pon(n, 2 * self.B)
        for n in ('MCX', 'MCY'):
            e.pon(n, 0)
        e.pon('IS', 0)

        def mira():
            self._carga(e.IS)
            for v in ('X0', 'X1', 'Y0', 'Y1'):
                m, c = 'MN' + v[0], 'MC' + v[0]
                self._min(m, self._c(m), self._c(v))
                self._max(c, self._c(c), self._c(v))
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.NS, mira)
        e.pon('JX1', e.JBX + self.B)
        e.pon('JY1', e.JBY + self.B)
        e.pon('JTI', 1)

        def uno():
            e.pon('JK', igual(e.JTI, 1) * e.JFI * (0 < e.NS)
                  + igual(e.JTI, 2) * e.JTR * (0 < e.NS)
                  + igual(e.JTI, 3) * e.JCLIP)
            e.si(e.JK, self._apunta_uno)
            e.pon('JTI', e.JTI + 1)
        e.mientras(e.JTI < 4, uno)
        e.pon('JCLIP', 0)
        self.nuevo_camino()

    def _apunta_uno(self):
        e, B = self.e, self.B
        e.pon('JANC', 0)
        for d, s in (('JEXA', 'MNX'), ('JEYA', 'MNY'), ('JEXB', 'MCX'),
                     ('JEYB', 'MCY')):
            e.pon(d, self._c(s))

        def trazo():
            # ancho en la celda: el de usuario por la raíz del determinante
            self._cero_sn()
            self._producto('JM0', 'JM3')
            self._suma_sn(e.JM1S + e.JM2S + 1, e.JM1M * e.JM2M)
            self._distancia('JRAI', e.P, e.N)
            self._raiz_entera(31)
            e.pon('JANC', e.JWD * e.JRAI // e.JD)
            self._min('JANC', e.JANC, B // 2)
            for c, a, b_ in (('X', e.JM0M, e.JM2M), ('Y', e.JM1M, e.JM3M)):
                # si la matriz deforma, la pluma puede ser más larga
                e.pon('T', e.JWD * (a + b_) // (2 * e.JD))
                self._max('T', e.T, e.JANC)
                self._min('T', e.T, B // 2)
                n, z = 'JE%sA' % c, 'JE%sB' % c
                e.si(self._c(n) < e.T, lambda: e.pon(n, 0),
                     lambda: e.pon(n, self._c(n) - e.T))
                e.pon(z, self._c(z) + e.T)
        e.si(igual(e.JTI, 2), trazo)
        e.pon('JSAL', (e.JEXA < B) + (e.JEYA < B)
              + (e.JX1 < e.JEXB) + (e.JY1 < e.JEYB))

        def copia():
            e.pon('JCOL', e.JFC)
            e.si(igual(e.JTI, 2), lambda: e.pon('JCOL', e.JTC))
            e.si(igual(e.CPT, 2), lambda: e.pon('JCOL', 1 << 24))
            e.pon('JALF', e.JAF)
            e.si(igual(e.JTI, 2), lambda: e.pon('JALF', e.JAT))
            e.pon('JRG', e.JFI)
            e.si(igual(e.JTI, 3), lambda: e.pon('JRG', e.JCLIP))
            e.pon('JNW', 0)
            e.pon('IS', 0)

            def segmento():
                self._carga(e.IS)
                e.pon('IS', e.IS + 1)
                # los rellenos se ciñen aquí al BBox; los trazos, al pintarlos
                e.si(e.JSAL * (1 - igual(e.JTI, 2)), self._parte,
                     self._escribe_tramo)
            e.mientras(e.IS < e.NS, segmento)

            def cine():
                for n, t in (('JEXA', e.JX1), ('JEXB', e.JX1),
                             ('JEYA', e.JY1), ('JEYB', e.JY1)):
                    self._ciñe(n, t)
                e.pon('JSAL', 0)
            e.si(1 - igual(e.JTI, 2), cine)
            for k, v in enumerate((
                    e.JNW * 5 + e.CELP + FICHA, e.JTI, e.JRG, e.JCOL, e.JNW,
                    e.JANC, e.JCAP, e.JUNI, e.JING, e.JDEP,
                    e.JEXA, e.JEYA, e.JEXB, e.JEYB, e.JSAL, e.JALF,
                    *(self._c(n + 'M') * 2 + self._c(n + 'S')
                      for n in _CTM[:4]))):
                e.escribe(e.CELP + k, v)
            e.pon('CELP', e.JNW * 5 + e.CELP + FICHA)
            e.si(igual(e.JTI, 3) * (e.JDEP < MAX_NIVEL),
                 lambda: e.pon('JDEP', e.JDEP + 1))
        # un tramo partido por las cuatro rectas del BBox da cinco como mucho
        e.si((e.NS * 25 + e.CELP + FICHA < self.CELFIN) * (e.NS * 5 < self.MITAD),
             copia, lambda: e.pon('JOK', 0))

    def _ciñe(self, n, alto):
        self._max(n, self._c(n), self.B)
        self._min(n, self._c(n), alto)

    def _escribe_tramo(self):
        e = self.e
        e.pon('Q', e.JNW * 5 + e.CELP + FICHA)
        for k, n in enumerate(('X0', 'Y0', 'X1', 'Y1', 'FL')):
            e.escribe(e.Q + k, self._c(n))
        e.pon('JNW', e.JNW + 1)

    def _parte(self):
        """Ciñe el tramo al BBox sin cambiar cuántas vueltas da por dentro.

        Se corta por las cuatro rectas del BBox y cada trozo se aplasta contra
        él: lo de fuera corre por el borde y el interior queda igual.
        """
        e, B = self.e, self.B
        NOM = ('X0', 'Y0', 'X1', 'Y1')

        def mete(vals, k):
            for i, v in enumerate(list(vals) + [k]):
                e.escribe(e.JSP * 5 + (self.CES + i), v)
            e.pon('JSP', e.JSP + 1)
        e.pon('JSP', 0)
        mete([self._c(n) for n in NOM], 0)

        def corta():
            e.pon('JINV', ex(1) < e.JSUB)
            e.pon('JLIM', B)
            e.si(igual(e.JSUB, 1), lambda: e.pon('JLIM', e.JX1))
            e.si(igual(e.JSUB, 3), lambda: e.pon('JLIM', e.JY1))
            noms = ('JPA', 'JOA', 'JPB', 'JOB')
            e.si(e.JINV,
                 lambda: [e.pon(d, self._c(s)) for d, s in
                          zip(noms, ('Y0', 'X0', 'Y1', 'X1'))],
                 lambda: [e.pon(d, self._c(s)) for d, s in zip(noms, NOM)])

            def dos():
                self._distancia('U', e.JPA, e.JLIM)
                self._distancia('V', e.JPA, e.JPB)
                self._distancia('L', e.JOA, e.JOB)
                e.pon('T', e.U * e.L // e.V)
                e.si(e.JOA < e.JOB, lambda: e.pon('U', e.JOA + e.T),
                     lambda: e.pon('U', e.JOA - e.T))
                e.pon('V', e.JLIM)
                e.si(e.JINV, lambda: (e.pon('T', e.U), e.pon('U', e.V),
                                      e.pon('V', e.T)))
                # corte en (V, U)
                mete((e.X0, e.Y0, e.V, e.U), e.JSUB + 1)
                mete((e.V, e.U, e.X1, e.Y1), e.JSUB + 1)
            e.si((e.JPA < e.JLIM) * (e.JLIM < e.JPB)
                 + (e.JPB < e.JLIM) * (e.JLIM < e.JPA),
                 dos, lambda: mete([self._c(n) for n in NOM], e.JSUB + 1))

        def acaba():
            for n, t in (('X0', e.JX1), ('X1', e.JX1),
                         ('Y0', e.JY1), ('Y1', e.JY1)):
                self._ciñe(n, t)
            e.si(1 - igual(e.X0, e.X1) * igual(e.Y0, e.Y1),
                 self._escribe_tramo)

        def saca():
            e.pon('JSP', e.JSP - 1)
            for i, n in enumerate(NOM + ('JSUB',)):
                e.pon(n, e.lee(e.JSP * 5 + (self.CES + i)))
            e.si(e.JSUB < 4, corta, acaba)
        e.mientras(e.JSP, saca)

    # --- pintado ---
    def mira_celda(self):
        """CELDIR = el patrón CELN se pinta con `pinta_celda`"""
        e = self.e
        e.pon('CELDIR', e.lee(e.CELN * FICHA + self.CEL))

    def _ficha(self, i):
        return ex(i) * FICHA + self.CEL

    def cel_matriz(self):
        self.baja_mira()
        self._cel_matriz()
        self.baja()

    def _cel_matriz(self):
        """CF = /Matrix · CTM inicial · página a píxeles (la Y hacia abajo)"""
        e = self.e
        # /Matrix con 24 bits de fracción
        for i in range(6):
            m, x = 'MP%dM' % i, 'MP%dE' % i
            e.pon('U', self._c(m) * 256)
            e.pon('V', 1)
            self._distancia('T', self._c(x), 64)
            e.mientras(e.T, lambda: (e.pon('V', e.V * 10), e.pon('T', e.T - 1)))
            e.si(self._c(x) < 64,
                 lambda m=m: e.pon(m, (e.U * 4096 + e.V // 2) // e.V // 4096),
                 lambda m=m: e.pon(m, e.U * e.V))
        for col in range(3):
            for fila in range(2):
                self._cero_sn()
                self._producto('MD%d' % fila, 'MP%d' % (2 * col))
                self._producto('MD%d' % (2 + fila), 'MP%d' % (2 * col + 1))
                if col == 2:
                    t = 'MD%d' % (4 + fila)
                    self._suma_sn(self._c(t + 'S'), self._c(t + 'M') * (1 << 24))
                d = 'CF%d' % (2 * col + fila)
                self._sm_de_sn(d, 10000)
                self._cero_sn()
                self._suma_sn(self._c(d + 'S') + fila,
                              self._c(d + 'M') * (e.MEY if fila else e.MEX))
                if col == 2 and fila:
                    self._suma_sn(0, e.H * (10000 << 24))
                self._sm_de_sn(d, 10000)

    def figura_celda(self):
        """El camino guardado, como máscara en un nivel libre: ver `pinta_celda`"""
        self.vuelca()
        self._apunta_caja()
        self._figura()
        self.e.pon('LHEC', 1)

    def figura_imagen(self):
        """Lo mismo con la máscara que dejó `Imagen.pinta`"""
        e = self.e
        self._apunta_caja()
        for n in ('CX0', 'CY0', 'CX1', 'CY1'):
            e.pon(n, getattr(e, 'IMZ' + n))
        e.pon('LNIV', e.IMZN)
        e.pon('LMAS', e.NPL - e.USO)
        e.pon('CLN', e.IMZN)
        e.pon('NIVEL', e.IMZN)
        e.pon('LHEC', 1)

    def rejilla(self):
        """LI0..LI1, LJ0..LJ1 = baldosas del patrón CELN que se ven en la caja
        de recorte; LCO = cuántas son, 0 si ninguna o demasiadas."""
        e, B = self.e, self.B
        # las medias, ya: dentro de las celdas ejecutadas puede no haber niveles
        # libres para sacarlas
        e.si(e.JHIJ * e.LNIV, lambda: self._prepara(solo_medias=True))
        e.pon('CTAB', e.CELN * FICHA + self.CEL)
        self._matriz_celda()
        e.pon('LCO', 0)
        e.si(igual(e.LHON, 0), lambda: e.pon('ZBM', 0))
        # sin paso, CSX o CSY llegan a 0: vale el que eligió `cel_ini`
        e.pon('JD', e.lee(e.CTAB + 5))
        for d, l in (('CSX', e.LSX), ('CSY', e.LSY)):
            e.si(igual(self._c(d), 0), lambda d=d, l=l: e.pon(
                d, (l * e.JD + UNO - 1) // UNO))

        def cuenta():
            self._caja_bbox()
            self._baldosas_vistas()
            # las menudas, una a una, dejan ver el fondo por las juntas
            e.pon('V', 0)
            e.si((e.LDET < (1 + 3 * (0 < e.FINO)) * (36 << 16))
                 * (ex(BASTAN) < e.lee(e.CTAB + 15)),
                 self._varios)
            e.si(e.V, lambda: e.pon('LCO', 0))
            e.si((ex(REPITE_JUSTAS) < e.LCO) * igual(e.LHON, 0)
                 * igual(e.MODO + e.MSK, 0)
                 * (igual(e.LAYM + e.LBXM, 0) + igual(e.LAXM + e.LBYM, 0)),
                 self._bloque)
            # dentro de otra ejecutada, solo si se distingue algo
            e.si((ex(MAX_EJECUTADAS) < e.LCO)
                 + (0 < e.LHON) * (e.LDET < LADO_DENTRO ** 2 * 65536),
                 lambda: e.pon('LCO', 0))
            # si la celda lo tapa todo, que por las juntas asome su color medio
            e.si((0 < e.LCO) * igual(e.MODO + e.MSK, 0) * igual(e.ALFA, 255)
                 * (ex(BASTAN) < e.lee(e.CTAB + 15))
                 * (ex(OPACA) < e.lee(e.CTAB + 11)), lambda: self._tapa(ex(255)))
        e.si(e.LDET * (e.CX0 < e.CX1) * (e.CY0 < e.CY1) * (0 < e.LNIV), cuenta)

    def _baldosas_vistas(self):
        """Las baldosas que se ven en la caja de recorte"""
        e = self.e
        self._indices()
        e.pon('LCO', 0)
        # `_indices` da el hueco por los dos lados
        e.pon('LI0', e.LI0 + 1)
        e.pon('LJ0', e.LJ0 + 1)
        e.si((e.LI0 < e.LI1) * (e.LJ0 < e.LJ1),
             lambda: e.pon('LCO', (e.LI1 - e.LI0) * (e.LJ1 - e.LJ0)))
        e.pon('LI1', e.LI1 - 1)
        e.pon('LJ1', e.LJ1 - 1)

    # --- un bloque, y copiarlo ---
    # Una retícula recta de miles de baldosas es el mismo dibujo una y otra vez.
    # Se ejecutan las de un bloque de la esquina, en una capa, y al acabar la capa
    # se compone por toda la figura.  El bloque son tantas baldosas como haga falta
    # para medir píxeles enteros; si no hay forma, cada copia se redondea.
    def _bloque(self):
        """ZBM = 1 y LI0..LJ1 = las del bloque, si sale a cuenta"""
        e = self.e
        for n in _COPIA:
            e.pon('ZC' + n, self._c(n))
        self._min('ZCCX1', e.CX1, e.W)
        self._min('ZCCY1', e.CY1, e.H)
        e.pon('ZBF', 0)
        for p, paso, c0, c1 in (('ZBX', e.LAXM + e.LBXM, e.CX0, e.ZCCX1),
                                ('ZBY', e.LAYM + e.LBYM, e.CY0, e.ZCCY1)):
            e.pon('ZBS', paso)
            e.pon('ZBE', (c1 - c0) * 65536)
            e.pon(p, e.ZBE)
            e.pon('ZBB', 1 << 60)
            e.pon('ZBN', 1)

            def prueba():
                e.pon('ZBL', e.ZBN * e.ZBS)
                e.pon('ZBN', e.ZBN + 1)

                def entero():
                    # no se repite: el bloque llega de lado a lado
                    e.pon('ZBN', MAX_PASOS + 1)
                    e.si(65536 // 8 < e.ZBB, lambda: (
                        e.pon('ZBB', 0), e.pon(p, e.ZBE)))

                def mira():
                    e.pon('ZBD', e.ZBL % 65536)
                    e.si(ex(32768) < e.ZBD, lambda: e.pon('ZBD', 65536 - e.ZBD))
                    # lo que se habrá ido en la última copia
                    e.pon('ZBD', e.ZBD * (e.ZBE // e.ZBL))
                    e.si((e.ZBD < e.ZBB) * (ex(8 * 65536) <= e.ZBL), lambda: (
                        e.pon('ZBB', e.ZBD), e.pon(p, e.ZBL)))
                    e.si(e.ZBB < 65536 // 8, lambda: (
                        e.pon(p, (self._c(p) + 32768) // 65536 * 65536),
                        e.pon('ZBN', MAX_PASOS + 1)))
                e.si(e.ZBL < e.ZBE, mira, entero)
            e.mientras(e.ZBN <= MAX_PASOS, prueba)
            e.si(ex(65536 // 8 - 1) < e.ZBB, lambda: e.pon('ZBF', 1))
        # sitio para la capa y para un nivel entero de recorte
        self._max('ZBL', e.NIVEL, e.CLN + 1)
        e.si((e.USO + e.ZBL + 3 < e.NPL) * (e.NCAPA + 2 < pintor.MAX_CAPAS)
             * (igual(e.ZBF, 0) + (ex(REPITE_TODAS) < e.LCO))
             # las menudas, si son demasiadas, por su color medio
             * ((e.LCO <= MAX_EJECUTADAS)
                + (ex(2 << 16) <= e.LAXM + e.LBXM)
                * (ex(2 << 16) <= e.LAYM + e.LBYM)), self._estrecha)

    def _estrecha(self):
        e = self.e
        e.pon('ZBE', e.LCO)
        for i, n in enumerate(('LI0', 'LI1', 'LJ0', 'LJ1')):
            e.pon('ZBQ%d' % i, self._c(n))
        # 2: aunque se mezclen, son demasiadas para ir una a una
        e.pon('ZBR', 2 * (ex(MAX_EJECUTADAS) < e.LCO))
        for c1, c0, p in (('CX1', e.CX0, e.ZBX), ('CY1', e.CY0, e.ZBY)):
            e.pon(c1, c0 + (p + 65535) // 65536 + 1)
        self._min('CX1', e.CX1, e.ZCCX1)
        self._min('CY1', e.CY1, e.ZCCY1)
        self._baldosas_vistas()
        e.pon('ZBM', (0 < e.LCO) * (e.LCO * 2 < e.ZBE))
        e.pon('ZBXE', e.CX1)
        e.pon('ZBYE', e.CY1)
        for n in ('CX1', 'CY1'):
            e.pon(n, self._c('ZC' + n))
        e.si(igual(e.ZBM, 0), self._baldosas_vistas)

    def bloque_abre(self):
        """La capa del bloque; CLN CX0..CY1 = su recorte.  Necesita USO, y en
        NIVEL el último ocupado"""
        e = self.e
        e.pon('ZBM', 2)
        for n in ('CX0', 'CY0'):
            e.pon(n, self._c('ZC' + n))
        e.pon('CX1', e.ZBXE)
        e.pon('CY1', e.ZBYE)
        self._max('CLN', e.NIVEL, e.ZCCLN)
        e.pon('CLN', e.CLN + 1)
        e.pon('NIVEL', e.CLN)
        e.pon('CAPA_I', 1)
        e.pon('CAPA_K', 0)
        self.abre_capa()
        e.pon('BCLN', (e.CLN - 1) * e.NPX + self.CL)
        self._nivel_nuevo(e.CLN)
        self._caja_de_recorte()
        self._en_caja(lambda: e.escribe(e.BCLN + e.I, 255))
        self._sin_lista(1)

    def bloque_copia(self):
        """Ya están las baldosas del bloque: a toda la figura"""
        e = self.e
        e.pon('ZBM', 0)
        self._saca_capa()
        self._ver_repone()
        e.si(1 - e.CVAC, self._copia_todo)

    def bloque_deshace(self):
        """Se mezclaban con el fondo, y en una capa no lo ven: como si nada"""
        e = self.e
        e.pon('ZBM', 0)
        self._saca_capa()
        self._ver_repone()
        e.si(1 - e.CVAC, lambda: self._en_caja(
            lambda: e.escribe(e.I + self.LZ, e.lee(e.PLA + e.I))))

    def _copia_todo(self):
        e = self.e

        def cambia():
            e.pon('PIX', e.lee(e.I + self.LZ))
            e.escribe(e.I + self.LZ, e.lee(e.PLA + e.I))
            e.escribe(e.PLA + e.I, e.PIX)
        self._en_caja(cambia)
        self._cambia()
        for n in _COPIA:
            e.pon(n, self._c('ZC' + n))
        for n, v in (('ALFA', 255), ('MODO', 0), ('MSK', 0), ('UBOR', e.BORDES)):
            e.pon(n, v)
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL))

        def pixel():
            e.pon('PIX', e.lee(e.ZBJ))

            def visible():
                e.pon('COLOR', e.PIX % (1 << 24))
                self._desglosa('PIX', 'CR', 'CG', 'CB', 'A')
                self.compone()
            e.si(e.PIX < pintor.VACIO, visible)
            e.pon('I', e.I + 1)
            e.pon('ZBJ', e.ZBJ + 1)

        def tramo():
            e.pon('ZBU', e.ZBU + e.ZBX)
            e.pon('ZBXE', e.CX0 + (e.ZBU + 32768) // 65536)
            self._min('ZBXE', e.ZBXE, e.CX1)
            e.pon('ZBJ', e.ZBL)
            e.pon('ZBXE', e.Y * e.W + e.ZBXE)
            e.mientras(e.I < e.ZBXE, pixel)

        def fila():
            e.pon('ZBU', 0)
            e.pon('I', e.Y * e.W + e.CX0)
            e.pon('ZBE', e.Y * e.W + e.CX1)
            e.mientras(e.I < e.ZBE, tramo)
            e.pon('Y', e.Y + 1)
            e.pon('ZBL', e.ZBL + e.W)

        def banda():
            e.pon('ZBV', e.ZBV + e.ZBY)
            e.pon('ZBYE', e.CY0 + (e.ZBV + 32768) // 65536)
            self._min('ZBYE', e.ZBYE, e.CY1)
            # la fila del bloque de la que se copia
            e.pon('ZBL', e.CY0 * e.W + e.CX0 + e.PLA)
            e.mientras(e.Y < e.ZBYE, fila)
        e.pon('ZBV', 0)
        e.pon('Y', e.CY0)
        e.mientras(e.Y < e.CY1, banda)
        e.pon('A', 0)
        e.pon('BORDES', e.UBOR)

    def pinta_celda(self):
        """Rellena la figura con el patrón CELN; el camino sigue vivo.

        Va detrás de `figura_celda` o de `mascara_trazo`.

        Usa PAR, RA, NIVEL y el recorte activo; RR, RG y RB si la celda no trae
        color.
        """
        e = self.e
        self.vuelca()
        self._cambia()
        e.pon('RELLENA', 0)
        e.pon('CTAB', e.CELN * FICHA + self.CEL)
        e.pon('LHEC', 0)
        e.si((e.CX0 < e.CX1) * (e.CY0 < e.CY1) * e.LNIV, self._en_grupo)
        for n in _COPIA + ('NIVEL',):
            e.pon(n, self._c('LG' + n))

    def _apunta_caja(self):
        for n in _COPIA + ('NIVEL',):
            self.e.pon('LG' + n, self._c(n))

    def mascara_trazo(self):
        """El trazo del camino guardado, como máscara en un nivel libre.

        Es la figura de un trazo con patrón: detrás va `pinta_celda` o un
        sombreado.  Sin nivel libre la caja queda vacía.
        """
        e = self.e
        self.vuelca()
        self._cierre_implicito()
        self._min('CX1', e.CX1, e.W)
        self._min('CY1', e.CY1, e.H)
        self._apunta_caja()
        e.pon('BASE', e.ORI)
        e.pon('NT', e.NS)
        self._prepara_guiones()
        e.pon('REGLA', 0)
        self._pluma()
        self._simplifica()
        e.si(e.GN, self._guiones)
        self._traza_lista()
        self._trazo_nuevo()
        e.pon('DEF', 0)
        self._a_nivel()
        e.si(1 - (0 < e.LNIV), lambda: e.pon('CX1', e.CX0))
        e.pon('LHEC', 1)

    def _en_grupo(self):
        """La opacidad, el modo de mezcla y la máscara son del mosaico entero:
        donde dos trazos de la celda se pisan no se transparentan.  Se pinta
        opaco en una capa y se compone; si no cabe, cada trazo lleva lo suyo.
        """
        e = self.e
        e.pon('LOPA', e.RA)
        e.pon('LMOD', e.MODO)
        e.pon('LMSK', e.MSK)
        e.pon('LGRU', 0)

        def capa():
            for n, v in (('MODO', 0), ('MSK', 0), ('CAPA_I', 1), ('CAPA_K', 0),
                         ('NIVEL', e.LNIV + 1)):
                e.pon(n, v)
            self.abre_capa()
            e.si(e.VIS, lambda: (e.pon('LGRU', 1), e.pon('LOPA', 255),
                                 e.pon('LMAS', e.LMAS - 1)),
                 lambda: (e.pon('MODO', e.LMOD), e.pon('MSK', e.LMSK)))

        def compone():
            e.pon('ALFA', e.RA)
            e.pon('MODO', e.LMOD)
            e.pon('MSK', e.LMSK)
            self.cierra_capa()
            e.pon('USO', e.USO - 1)
        e.si((e.RA < 255) + e.MODO + e.MSK, capa)
        self._prepara()
        e.si(e.LGRU, compone)

    def _figura(self):
        """Deja el camino como máscara en un nivel libre; LNIV = 0 si no hay."""
        e = self.e
        self._cierre_implicito()
        # ya cerrado: que `ejecuta` no lo repita
        e.pon('CUX', e.SUX)
        e.pon('CUY', e.SUY)
        e.pon('BASE', e.ORI)
        e.pon('IS', 0)

        def una():
            self._carga(e.IS)
            self.arista()
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.NS, una)
        e.pon('REGLA', e.PAR)
        self._a_nivel()

    def _a_nivel(self):
        """Lo acumulado, recortado, a un nivel libre"""
        e = self.e
        e.pon('LMAS', e.NPL - e.USO)
        # NIVEL es el primero que no guarda ningún q
        self._max('LNIV', e.NIVEL, e.CLN + 1)
        e.si(e.LMAS < e.LNIV, lambda: e.pon('LNIV', 0))
        e.pon('NIVEL', e.LNIV)
        e.si(e.LNIV, self.recorta, self._tira)

    def _tira(self):
        """Sin nivel libre: vacía el acumulador y sigue con el recorte que hay"""
        self._barre(lambda: None)
        self.camino_vacio()

    def _prepara(self, solo_medias=False):
        """Retícula y clases; y a pintar.  Antes, los colores medios que falten,
        del último patrón al primero: los hijos se leen detrás de su padre.
        LQUE: 0 nada, 1 una media, 2 lo pedido, 3 acabar."""
        e = self.e
        e.pon('LME', 0)
        e.si(e.JHIJ, lambda: e.pon('LME', e.CELM))
        e.pon('JHIJ', 0)
        e.pon('LPRO', 0)
        e.pon('LQUE', 0)

        def media():
            e.pon('LME', e.LME - 1)
            e.pon('LQUE', 0)
            e.pon('CTAB', e.LME * FICHA + self.CEL)
            e.si(igual(e.lee(e.CTAB + 11), 0), self._abre_media)

        def pedido():
            e.pon('LQUE', 2)
            e.pon('CTAB', e.CELN * FICHA + self.CEL)
            self._matriz_celda()
            e.si((0 < e.LDET) * (e.LDET < LADO_FONDO ** 2 * 65536), menuda)
            e.si((1 < e.LQUE) * (0 < e.LDET), self._amplia)

        def menuda():
            # primero su color medio, si no se sabe; luego se vuelve por aquí
            self._varios()
            e.si(e.V, lambda: e.si(
                e.lee(e.CTAB + 11), self._fondo_opaco, lambda: (
                    e.pon('LME', e.CELN + 1), e.pon('LPRO', 1),
                    e.pon('LQUE', 0))))

        def vuelta():
            e.si(e.LME, media,
                 (lambda: e.pon('LQUE', 3)) if solo_medias else pedido)
            e.si((0 < e.LQUE) * (e.LQUE < 3) * (0 < e.LDET), self._clases)
            e.si(igual(e.LQUE, 1), self._cierra_media)
            e.si(e.LPRO * (e.LQUE < 2) * (e.LME < e.CELN + 1), lambda: (
                e.pon('LPRO', 0), e.pon('LME', 0)))
        e.mientras(e.LQUE < 2, vuelta)

    def _varios(self):
        """V = la celda CTAB trae sus colores y más de un trazo"""
        e = self.e
        e.pon('LDE', e.LP)
        e.pon('U', 0)
        e.pon('V', 0)

        def mira():
            def pinta():
                e.pon('U', e.U + 1)
                e.pon('T', e.lee(e.LDE + 3))
                e.si((ex((1 << 24) - 1) < e.T) * (e.T < HIJO),
                     lambda: e.pon('V', 1))
            e.si(e.lee(e.LDE + 1) < 3, pinta)
            e.pon('LDE', e.lee(e.LDE))
        e.mientras(e.LDE < e.LFIN, mira)
        e.pon('V', (1 - e.V) * (1 < e.U))

    def _fondo_opaco(self):
        """Una celda pequeña que lo tapa todo: debajo, su color medio.

        Dos figuras pegadas a medio píxel lo cubren a medias cada una, y por la
        raya asomaría lo que haya debajo del mosaico.
        """
        e = self.e
        # y si no pasa del píxel de la página, con eso basta
        e.pon('LQUE', 2 + (e.LDET < (1 + (e.FNZ * e.FNZ - 1) * (0 < e.FINO)) * UN_PIXEL))
        e.si(igual(e.LQUE, 3) + (ex(OPACA) < e.lee(e.CTAB + 11)),
             lambda: self._tapa(e.LOPA))

    def _tapa(self, opacidad):
        """El color medio de la celda CTAB, por toda la figura"""
        e = self.e
        self._cambia()
        e.pon('COLOR', e.lee(e.CTAB + 10))
        for n, k in (('CR', 1), ('CG', 256), ('CB', 65536)):
            e.pon(n, e.COLOR // k % 256)
        e.pon('ALFA', (opacidad * (e.lee(e.CTAB + 11) - 1) + 127) // 255)
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL))
        self._caja_de_recorte()
        self._en_caja(lambda: (e.pon('A', 255), self.compone()))
        e.pon('A', 0)

    def _abre_media(self):
        """Prepara una capa con una sola baldosa del patrón CTAB, de lado LMS"""
        e = self.e
        e.escribe(e.CTAB + 11, 1)
        e.pon('LCALA', 0)
        for k, n in enumerate(_COPIA + ('NIVEL', 'LMAS', 'LOPA')):
            e.escribe(self.CEM + k, self._c(n))
        self._min('LMS', e.W, e.H)
        self._min('LMS', e.LMS, LADO_MEDIA)
        for n, v in (('CX0', 0), ('CY0', 0), ('CX1', e.LMS), ('CY1', e.LMS),
                     ('CLN', e.CLN + 1), ('NIVEL', e.CLN + 1), ('LOPA', 255),
                     ('CAPA_I', 1), ('CAPA_K', 0)):
            e.pon(n, v)
        self.abre_capa()

        def hay():
            e.pon('LQUE', 1)
            e.pon('LMAS', e.NPL - e.USO)
            e.pon('BCLN', (e.CLN - 1) * e.NPX + self.CL)
            self._nivel_nuevo(e.CLN)
            self._en_caja(lambda: e.escribe(e.BCLN + e.I, 255))
            self._lee_ficha()
            for k in range(4):
                e.pon('LA%dS' % k, 0)
                e.pon('LA%dM' % k, 0)
            for k, s in ((0, 'LSX'), (3, 'LSY')):
                e.si(self._c(s), lambda k=k, s=s: e.pon(
                    'LA%dM' % k, e.LMS * (UNO << 16) // self._c(s)))
            e.pon('LOX', BQ)
            e.pon('LOY', BQ)
            e.pon('LRX', 0)
            e.pon('LRY', 0)
            self._reticula()
        e.si(e.VIS, hay, self._sale_media)

    def _cierra_media(self):
        """Apunta el color medio (10) y la opacidad de lo que hay en la capa"""
        e = self.e
        self._abre_ya()
        self._saca_capa()
        self._ver_repone()
        e.pon('USO', e.USO - 1)
        for n in ('LMR', 'LMG', 'LMB', 'LMA'):
            e.pon(n, 0)

        def pixel():
            e.pon('PIX', e.lee(e.I + self.LZ))
            e.escribe(e.I + self.LZ, e.lee(e.PLA + e.I))
            self._desglosa('PIX', 'CR', 'CG', 'CB', 'A')
            for d, c in (('LMR', 'CR'), ('LMG', 'CG'), ('LMB', 'CB')):
                e.pon(d, self._c(d) + self._c(c) * e.A)
            e.pon('LMA', e.LMA + e.A)
        self._en_caja(pixel)
        e.pon('CTAB', e.LME * FICHA + self.CEL)

        def algo():
            r, g, b_ = [(self._c(n) + e.LMA // 2) // e.LMA
                        for n in ('LMR', 'LMG', 'LMB')]
            e.escribe(e.CTAB + 10, (b_ * 256 + g) * 256 + r)
        e.si(e.LMA, algo)
        e.escribe(e.CTAB + 11,
                  (e.LMA + e.LMS * e.LMS // 2) // (e.LMS * e.LMS) + 1)
        # la opacidad es a ojo: que no pase por maciza
        e.pon('T', e.lee(e.CTAB + 11))
        e.si(e.LCALA * (ex(OPACA) < e.T), lambda: e.escribe(e.CTAB + 11, OPACA))
        self._sale_media()

    def _sale_media(self):
        for k, n in enumerate(_COPIA + ('NIVEL', 'LMAS', 'LOPA')):
            self.e.pon(n, self.e.lee(self.CEM + k))

    def _lee_ficha(self):
        e = self.e
        for k, n in enumerate(('LP', 'LFIN', 'JX0', 'JY0', 'JD', 'LSX', 'LSY',
                               'JBX', 'JBY'), 1):
            e.pon(n, e.lee(e.CTAB + k))
        # lo que se pierde al redondear los pasos: en celdas muy alargadas se
        # nota de baldosa en baldosa
        for k, d in ((13, 'LRX'), (14, 'LRY')):
            e.pon(d, 0)
            e.si(e.JD, lambda k=k, d=d: e.pon(
                d, e.lee(e.CTAB + k) * UNO % e.JD * 4096 // e.JD))

    def _matriz_celda(self):
        """Matriz de la celda normalizada, de la ficha CTAB, y su retícula"""
        e = self.e
        self._lee_ficha()
        # esquina del BBox en píxeles
        for d, s in (('JU0', 'JX0'), ('JV0', 'JY0')):
            e.pon(d + 'S', self._c(s) < BQ)
            self._distancia(d + 'M', self._c(s), BQ)
        for fila, d in enumerate(('LOX', 'LOY')):
            self._cero_sn()
            self._producto('CF%d' % fila, 'JU0')
            self._producto('CF%d' % (2 + fila), 'JV0')
            t = 'CF%d' % (4 + fila)
            self._suma_sn(self._c(t + 'S'), self._c(t + 'M') * 65536)
            self._sesgada_de_sn(d, BQ, 1 << 24)
        for k in range(4):
            e.pon('LA%dS' % k, self._c('CF%dS' % k))
            e.pon('LA%dM' % k, self._c('CF%dM' % k) * e.JD // (1 << 24))
        self._reticula()

    def _reticula(self):
        """Pasos en 1/65536 px y LDET = |A x B| en 1/65536 de píxel cuadrado"""
        e = self.e
        for d, k, s, r in (('LAX', 0, 'LSX', 'LRX'), ('LAY', 1, 'LSX', 'LRX'),
                           ('LBX', 2, 'LSY', 'LRY'), ('LBY', 3, 'LSY', 'LRY')):
            e.pon(d + 'S', self._c('LA%dS' % k))
            e.pon(d + 'M', (
                self._c('LA%dM' % k) * self._c(s)
                + self._c('LA%dM' % k) * self._c(r) // 4096 + UNO // 2) // UNO)
        self._cero_sn()
        for a, b_, s in (('LAX', 'LBY', 0), ('LAY', 'LBX', 1)):
            self._suma_sn(self._c(a + 'S') + self._c(b_ + 'S') + s,
                          (self._c(a + 'M') // 16) * (self._c(b_ + 'M') // 16))
        e.pon('LDS', e.P < e.N)
        self._distancia('LDET', e.P, e.N)
        e.pon('LDET', e.LDET // 256)

    def _amplia(self):
        """Con baldosas de menos de un píxel, agranda la celda.

        El tono medio no cambia y se evita recorrer millones de baldosas que
        no se distinguen.
        """
        e = self.e
        e.pon('LCO', (e.CX1 - e.CX0) * (e.CY1 - e.CY0) * 65536 // e.LDET)

        def muchas():
            e.pon('JRAI', ex(65536 * 4) // e.LDET)
            self._raiz_entera(16)
            e.pon('LAM', e.JRAI + 1)
            for k in range(4):
                e.pon('LA%dM' % k, self._c('LA%dM' % k) * e.LAM)
            self._reticula()

        def estrecha():
            """Si solo un paso es de menos de un píxel, se alarga ese: por el
            otro lado las baldosas se distinguen"""
            for d, v in (('U', 'LA'), ('V', 'LB')):
                self._max(d, self._c(v + 'XM'), self._c(v + 'YM'))
            for a, z, ks in ((e.U, e.V, (0, 1)), (e.V, e.U, (2, 3))):
                e.si((0 < a) * (a < 1 << 14) * (ex(1 << 17) < z), lambda a=a, ks=ks: (
                    e.pon('LAM', ex(1 << 17) // a + 1),
                    [e.pon('LA%dM' % k, self._c('LA%dM' % k) * e.LAM)
                     for k in ks]))
            self._reticula()
            e.pon('LCO', (e.CX1 - e.CX0) * (e.CY1 - e.CY0) * 65536 // e.LDET)
        e.si(e.LDET < 65536, estrecha)
        e.si((e.LDET < 65536) + (ex(MAX_BALDOSAS) < e.LCO), muchas)

    def _cuantas(self, d, largo, paso):
        """d = clases para que piezas de ese largo no se pisen con ese paso"""
        e = self.e
        e.pon(d, 1)
        e.si(ex(paso) + 64 < largo, lambda: e.pon(d, (largo + paso - 65) // paso))
        e.si(ex(MAX_CLASES) < self._c(d), lambda: e.pon(d, MAX_CLASES))

    def _clases(self):
        """Clases que exige el BBox, y todos los trazos en cada una"""
        e, B = self.e, self.B
        # caja de lo que de verdad pinta la celda, dentro del BBox
        e.pon('MNX', e.JBX + B)
        e.pon('MNY', e.JBY + B)
        e.pon('MCX', B)
        e.pon('MCY', B)
        e.pon('LDE', e.LP)
        e.pon('LVAR', 0)
        e.pon('JCOL', 0)

        def mira():
            def pinta():
                # LVAR = hay más de un color
                e.pon('T', e.lee(e.LDE + 3) + 1)
                e.si(e.JCOL * (1 - igual(e.JCOL, e.T)), lambda: e.pon('LVAR', 1))
                e.pon('JCOL', e.T)
                e.si(e.lee(e.LDE + 15) < 255, lambda: e.pon('LVAR', 1))
                for k, m in enumerate(('MNX', 'MNY', 'MCX', 'MCY')):
                    e.pon('T', e.lee(e.LDE + (10 + k)))
                    (self._min if k < 2 else self._max)(m, self._c(m), e.T)
            e.si(e.lee(e.LDE + 1) < 3, pinta)
            e.pon('LDE', e.lee(e.LDE))
        e.mientras(e.LDE < e.LFIN, mira)
        self._max('MNX', e.MNX, B)
        self._max('MNY', e.MNY, B)
        self._min('MCX', e.MCX, e.JBX + B)
        self._min('MCY', e.MCY, e.JBY + B)

        def trazo():
            self._trazo_celda()
            e.pon('LDE', e.lee(e.LDE))

        def clase():
            e.pon('LDE', e.LP)
            e.mientras(e.LDE < e.LFIN, trazo)
            e.pon('LCI', e.LCI + 1)

        def fila():
            e.pon('LCI', 0)
            e.mientras(e.LCI < e.LKX, clase)
            e.pon('LCJ', e.LCJ + 1)

        def algo():
            e.pon('U', e.MCX - e.MNX)
            e.pon('V', e.MCY - e.MNY)
            self._cuantas('LKX', e.U, e.LSX)
            self._cuantas('LKY', e.V, e.LSY)
            e.pon('LOI', 0)
            e.pon('LOJ', 0)
            e.si(e.LVAR * (1 < e.LKX * e.LKY), self._ordena)
            self._guarda_nivel(0)
            e.pon('LCJ', 0)
            e.mientras(e.LCJ < e.LKY, fila)
        e.si((e.MNX < e.MCX) * (e.MNY < e.MCY), algo)

    def _ordena(self):
        """Una clase por baldosa visible, si no son muchas.

        Donde se pisan trazos de distinto color manda la baldosa de índice
        mayor.  Las clases por restos no dan ese orden: la -1 iría tras la 0.
        LOI y LOJ corren los restos para que la primera visible sea la 0.
        """
        e = self.e
        self._caja_bbox()
        self._indices()

        def una_a_una():
            for k, o, i in (('LKX', 'LOI', 'LI'), ('LKY', 'LOJ', 'LJ')):
                e.pon(k, self._c(i + '1') + 1 - self._c(i + '0'))
                e.pon(o, self._c(k) - self._c(i + '0') % self._c(k))
        e.si((e.LI1 + 1 - e.LI0) * (e.LJ1 + 1 - e.LJ0) < MAX_EN_ORDEN + 1,
             una_a_una)

    def _caja_bbox(self):
        """LUA..LVB = caja del BBox en la baldosa 0, en pantalla"""
        e, B = self.e, self.B
        self._caja_vacia('L')
        x1, y1 = e.JBX + B, e.JBY + B
        for x, y in ((B, B), (x1, B), (x1, y1), (B, y1)):
            self._a_lienzo(x, y)
            self._crece('L')
        for d, s in (('LUA', 'X0'), ('LVA', 'Y0'), ('LUB', 'X1'), ('LVB', 'Y1')):
            e.pon(d, self._c('L' + s))

    def _guarda_nivel(self, i):
        """Apunta el recorte activo como nivel i de la celda."""
        e = self.e
        for k, n in enumerate(_COPIA):
            e.escribe(ex(i) * 5 + (self.CEV + k), self._c(n))

    def _saca_nivel(self, i):
        e = self.e
        for k, n in enumerate(_COPIA):
            e.pon(n, e.lee(ex(i) * 5 + (self.CEV + k)))

    def _a_lienzo(self, x, y):
        """LPX, LPY = punto de la celda en 1/65536 px, en la baldosa 0"""
        e = self.e
        for d, s in (('JU0', x), ('JV0', y)):
            e.pon(d + 'S', ex(s) < self.B)
            self._distancia(d + 'M', s, self.B)
        for fila, d, o in ((0, 'LPX', 'LOX'), (1, 'LPY', 'LOY')):
            self._cero_sn()
            self._producto('LA%d' % fila, 'JU0')
            self._producto('LA%d' % (2 + fila), 'JV0')
            self._sesgada_de_sn(d, self._c(o), UNO)

    def _caja_vacia(self, p):
        e = self.e
        for n in ('X0', 'Y0'):
            e.pon(p + n, 2 * BQ)
        for n in ('X1', 'Y1'):
            e.pon(p + n, 0)

    def _crece(self, p):
        """La caja p incluye LPX, LPY."""
        for c in 'XY':
            v = self._c('LP' + c)
            a, b_ = p + c + '0', p + c + '1'
            self._min(a, self._c(a), v)
            self._max(b_, self._c(b_), v)

    def _trazo_celda(self):
        """Pinta (o recorta) el trazo LDE en las baldosas de la clase LCI, LCJ"""
        e, B = self.e, self.B
        for k, n in enumerate(('LTI', 'REGLA', 'JCOL', 'LNS', 'JANC', 'REMATE',
                               'UNION', 'INGLETE', 'JDEP', 'JEXA', 'JEYA',
                               'JEXB', 'JEYB', 'JSAL', 'JALF'), 1):
            e.pon(n, e.lee(e.LDE + k))
        # regla par-impar, solo de rellenos y recortes
        e.pon('LVE', igual(e.REGLA, 2) * (1 - igual(e.LTI, 2)))

        e.pon('ALFA', (e.LOPA * e.JALF + 127) // 255)

        def hijo():
            e.pon('T', (e.JCOL - HIJO) * FICHA + self.CEL)
            e.pon('JCOL', e.lee(e.T + 10))
            # con huecos y pisándose: puede que caigan todos en el mismo sitio
            e.si((e.lee(e.T + 11) < 256) * (e.JSAL + (1 < e.LKX * e.LKY)),
                 lambda: e.pon('LCALA', 1))
            e.pon('ALFA', (e.ALFA * (e.lee(e.T + 11) - 1) + 127) // 255)
            e.si(igual(e.LQUE, 1), lambda: (
                self._min('T', e.lee(e.CTAB + 15), e.lee(e.T + 15) + 1),
                e.escribe(e.CTAB + 15, e.T)))
        e.si(ex(HIJO - 1) < e.JCOL, hijo)

        def propio():
            for n, k in (('CR', 1), ('CG', 256), ('CB', 65536)):
                e.pon(n, e.JCOL // k % 256)
        e.si(e.JCOL < (1 << 24), propio, lambda: (
            e.pon('CR', e.RR), e.pon('CG', e.RG), e.pon('CB', e.RB)))

        # clases de un trazo que se sale, si el BBox no pedía ya otras
        e.pon('LQX', 1)
        e.pon('LQY', 1)

        def propias():
            for q, a, z, largo, paso in (
                    ('LQX', 'JEXA', 'JEXB', e.JBX, e.LSX),
                    ('LQY', 'JEYA', 'JEYB', e.JBY, e.LSY)):
                self._min('V', self._c(a), B)
                self._max('U', self._c(z), largo + B)
                e.pon('U', e.U - e.V)
                self._cuantas(q, e.U, paso)
        e.si(e.JSAL * igual(e.LKX * e.LKY, 1), propias)
        e.pon('LMX', e.LKX * e.LQX)
        e.pon('LMY', e.LKY * e.LQY)

        # el trazo en pantalla, y su caja
        self._caja_vacia('L')
        e.pon('IS', 0)

        def segmento():
            e.pon('BASE', e.LDE + FICHA)
            self._carga(e.IS)
            e.pon('BASE', e.IS * 5 + self.REL)
            for a, b_, k in (('X0', 'Y0', 0), ('X1', 'Y1', 2)):
                self._a_lienzo(self._c(a), self._c(b_))
                e.escribe(e.BASE + k, e.LPX)
                e.escribe(e.BASE + (k + 1), e.LPY)
                self._crece('L')
            e.escribe(e.BASE + 4, e.FL)
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.LNS, segmento)

        def ancho():
            self._cero_sn()
            self._producto('LA0', 'LA3')
            self._suma_sn(e.LA1S + e.LA2S + 1, e.LA1M * e.LA2M)
            self._distancia('JRAI', e.P, e.N)
            self._raiz_entera(31)
            e.pon('ANCHO', e.JANC * e.JRAI // (UNO * 256))
            self._forma_celda()
            # igual que los trazos de la página: el muy fino, más ancho y más claro
            e.si(e.JANC, lambda: e.si(e.ANCHO < pintor.FINO, lambda: (
                e.pon('ALFA', (e.ALFA * (e.JANC * e.JRAI // (UNO * 4))
                               + 32 * pintor.FINO) // (64 * pintor.FINO)),
                self._min('ALFA', e.ALFA, 255),
                e.pon('ANCHO', pintor.FINO))),
                 lambda: e.pon('ANCHO', 256))
            self._min('ANCHO', e.ANCHO, 2 * pintor.SN - 2)
            e.pon('HW', e.ANCHO // 2)
            e.si(e.DEF, lambda: e.pon('HW', e.DF1 // 256 + 1))
            # sitio para el inglete
            e.pon('U', e.HW * 256 * (2 + igual(e.UNION, 0) * 8))
            for n in ('X0', 'Y0'):
                e.pon('L' + n, self._c('L' + n) - e.U)
            for n in ('X1', 'Y1'):
                e.pon('L' + n, self._c('L' + n) + e.U)
        e.si(igual(e.LTI, 2), ancho)

        # suelto: poca tinta y sin tocar a la vecina; se barre cada baldosa
        e.pon('LSU', 0)

        def quiza():
            e.pon('U', ((e.LX1 - e.LX0) // 65536 + 8)
                  * ((e.LY1 - e.LY0) // 65536 + 8))
            e.pon('LSU', (e.U * 2 < e.LDET // 65536)
                  * (e.JEXB < e.JEXA + e.LSX) * (e.JEYB < e.JEYA + e.LSY))
        e.si((e.LTI < 3) * (0 < e.LNS), quiza)

        def bbox():
            """El BBox en pantalla, para el trazo que se sale de él"""
            self._caja_vacia('LF')
            x1, y1 = e.JBX + B, e.JBY + B
            for k, (x, y) in enumerate(((B, B), (x1, B), (x1, y1), (B, y1))):
                self._a_lienzo(x, y)
                self._crece('LF')
                for q in (k * 5, (k + 3) % 4 * 5 + 2):
                    e.escribe(self.CEB + q, e.LPX)
                    e.escribe(self.CEB + q + 1, e.LPY)
        e.si(e.JSAL, bbox)

        def fase():
            # 1: máscara con los BBox de la clase; 2: el propio trazo
            def lista(li, n, p):
                e.pon('LLI', li)
                e.pon('LNL', n)
                for d, s in (('LUA', 'X0'), ('LVA', 'Y0'), ('LUB', 'X1'),
                             ('LVB', 'Y1')):
                    e.pon(d, self._c(p + s))
            e.si(igual(e.LFA, 1), lambda: lista(self.CEB, 4, 'LF'),
                 lambda: lista(self.REL, e.LNS, 'L'))
            self._baldosas()

            def recorte():
                e.pon('REGLA', e.LVE)
                e.pon('NIVEL', e.CLN + 1)
                e.si(e.CLN < e.LMAS, self._recorta_celda, self._tira)

            def tinta():
                e.pon('REGLA', e.LVE)
                self.pinta()
            e.si(igual(e.LFA, 1) + igual(e.LTI, 3), recorte, tinta)
            e.pon('LFA', e.LFA + 1)

        def clase():
            self._saca_nivel(e.JDEP)
            e.pon('LFA', 1 + igual(e.JSAL, 0))
            e.mientras(e.LFA < 3, fase)
            e.si(igual(e.LTI, 3), lambda: self._guarda_nivel(e.JDEP + 1))
            e.pon('LDI', e.LDI + 1)

        def fila():
            e.pon('LDI', 0)
            e.mientras(e.LDI < e.LQX, clase)
            e.pon('LDJ', e.LDJ + 1)
        e.pon('LDJ', 0)
        e.mientras(e.LDJ < e.LQY, fila)
        e.pon('DEF', 0)

    def _forma_celda(self):
        """GM = la matriz del trazo LDE entre la raíz de su determinante, y la
        elipse de la pluma si deforma (ver `_pluma` y Geometria.forma)."""
        e = self.e
        e.pon('DEF', 0)
        for i in range(4):
            e.pon('T', e.lee(e.LDE + (16 + i)))
            e.pon('JA%dS' % i, e.T % 2)
            e.pon('JA%dM' % i, e.T // 2)
        for col in (0, 2):
            for f in (0, 1):
                self._cero_sn()
                self._producto('LA%d' % f, 'JA%d' % col)
                self._producto('LA%d' % (2 + f), 'JA%d' % (col + 1))
                self._sm_de_sn('GM%d' % (col + f), 4096)
                # la y del pintor va hacia abajo
                if f:
                    e.pon('GM%dS' % (col + 1), 1 - self._c('GM%dS' % (col + 1)))
        e.pon('V', (e.GM0M + e.GM1M + e.GM2M + e.GM3M) // 1024)
        e.si((e.GM0M + e.V < e.GM3M) + (e.GM3M + e.V < e.GM0M)
             + (e.GM1M + e.V < e.GM2M) + (e.GM2M + e.V < e.GM1M)
             + (e.V < e.GM0M) * (e.V < e.GM1M)
             * igual((e.GM0S + e.GM3S) % 2, (e.GM1S + e.GM2S) % 2),
             self._normaliza_forma)

    def _normaliza_forma(self):
        e = self.e
        GM = ['GM%dM' % i for i in range(4)]
        # el mayor, entre 2**28 y 2**29, para que los productos quepan
        e.pon('V', 0)
        for n in GM:
            self._max('V', e.V, self._c(n))
        e.mientras(ex(1 << 29) < e.V, lambda: (
            [e.pon(n, self._c(n) // 2) for n in GM], e.pon('V', e.V // 2)))
        e.mientras((0 < e.V) * (e.V < 1 << 28), lambda: (
            [e.pon(n, self._c(n) * 2) for n in GM], e.pon('V', e.V * 2)))
        self._cero_sn()
        self._producto('GM0', 'GM3')
        self._suma_sn(e.GM1S + e.GM2S + 1, e.GM1M * e.GM2M)
        self._distancia('JRAI', e.P, e.N)
        self._raiz_entera(31)

        def divide():
            for n in GM:
                e.pon(n, self._c(n) * 4096 // e.JRAI)
                self._min(n, self._c(n), pintor.FORMA // 2 - 1)
            self._elipse()
        e.si(e.JRAI, divide)

    def _recorta_celda(self):
        """Como `recorta`; la máscara de los BBox (LFA 1) va a todo o nada.

        Dos BBox vecinos comparten los píxeles del borde, y como cada uno se
        pinta en su clase, a medias dejarían una costura.
        """
        e = self.e
        self._max('CX0', e.CX0, e.MINX)
        self._max('CY0', e.CY0, e.MINY)
        self._min('CX1', e.CX1, e.MAXX)
        self._min('CY1', e.CY1, e.MAXY)
        e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL)
        e.pon('BCLN', (e.NIVEL - 1) * e.NPX + self.CL)
        self._nivel_nuevo(e.NIVEL)

        def pixel():
            e.pon('B0', e.A)
            e.si(igual(e.LFA, 1), lambda: e.pon('A', (127 < e.A) * 255))
            e.si(e.A, lambda: self._por(e.lee(e.BCL + e.I)))
            e.escribe(e.BCLN + e.I, e.A)
            e.pon('A', e.B0)
        self._barre(pixel)
        self._sin_lista()
        e.pon('CLN', e.NIVEL)
        self.camino_vacio()

    def _indices(self):
        """LI0..LI1 y LJ0..LJ1: baldosas en las que la caja LUA..LVB se ve"""
        e = self.e
        # desplazamientos que la acercan a lo visible, en 1/256 px con sesgo S
        S = 1 << 34
        for d, borde, c in (('MNX', e.CX0, 'LUB'), ('MCX', e.CX1, 'LUA'),
                            ('MNY', e.CY0, 'LVB'), ('MCY', e.CY1, 'LVA')):
            e.pon(d, borde * 256 + (S + BQ // 256) - self._c(c) // 256)

        def indices(d0, d1, u, v, sg):
            """Índices extremos en las cuatro esquinas: (x*u - y*v) / det"""
            e.pon(d0, 2 * IB)
            e.pon(d1, 0)
            for x in ('MNX', 'MCX'):
                for y in ('MNY', 'MCY'):
                    self._cero_sn()
                    for c, l, s in ((x, u, sg), (y, v, 1 - sg)):
                        e.pon('U', self._c(c) < S)
                        self._distancia('V', self._c(c), S)
                        # 8 bits de fracción por 12, y LDET lleva 16
                        self._suma_sn(e.U + self._c(l + 'S') + e.LDS + s,
                                      e.V * (self._c(l + 'M') // 16))
                    self._sesgada_de_sn('LK', IB, 16 * e.LDET, suelo=True)
                    self._min(d0, self._c(d0), e.LK)
                    self._max(d1, self._c(d1), e.LK)
        indices('LI0', 'LI1', 'LBY', 'LBX', 0)
        indices('LJ0', 'LJ1', 'LAY', 'LAX', 1)
        e.pon('LI1', e.LI1 + 1)
        e.pon('LJ1', e.LJ1 + 1)

    def _baldosas(self):
        """Acumula la lista LLI en las baldosas de la clase que se ven.

        LUA..LVB es la caja de la lista en la baldosa 0.
        """
        e = self.e
        self._indices()

        # primer índice de la clase, sin saltarse ninguno
        for i, m, c, k, d, o in (('LI0', 'LMX', 'LCI', 'LKX', 'LDI', 'LOI'),
                                 ('LJ0', 'LMY', 'LCJ', 'LKY', 'LDJ', 'LOJ')):
            mm = self._c(m)
            e.pon(i, self._c(i) - 1)
            e.pon('T', self._c(c) + self._c(k) * self._c(d) + mm)
            e.pon('U', (self._c(i) + self._c(o)) % mm)
            e.pon(i, self._c(i) + (e.T - e.U) % mm)
        for d, s in (('LCX', 'LAX'), ('LCY', 'LAY')):
            e.pon(d + 'S', self._c(s + 'S'))
            e.pon(d + 'M', self._c(s + 'M') * e.LMX)
        e.pon('LJ', e.LJ0)

        def fila():
            e.pon('LI', e.LI0)
            for n, i in (('JU0', 'LI'), ('JV0', 'LJ')):
                e.pon(n + 'S', self._c(i) < IB)
                self._distancia(n + 'M', self._c(i), IB)
            for d, a, b_ in (('LTX', 'LAX', 'LBX'), ('LTY', 'LAY', 'LBY')):
                self._cero_sn()
                self._producto(a, 'JU0')
                self._producto(b_, 'JV0')
                self._sesgada_de_sn(d, BQ, 1)

            def una():
                # 2*BQ es el cero de caja + baldosa
                e.pon('LVISTO',
                      (e.CX0 * 65536 + 2 * BQ < e.LUB + e.LTX)
                      * (e.LUA + e.LTX < e.CX1 * 65536 + 2 * BQ)
                      * (e.CY0 * 65536 + 2 * BQ < e.LVB + e.LTY)
                      * (e.LVA + e.LTY < e.CY1 * 65536 + 2 * BQ))
                e.si(e.LVISTO, self._baldosa)
                for d, s in (('LTX', 'LCX'), ('LTY', 'LCY')):
                    m = self._c(s + 'M')
                    e.si(self._c(s + 'S'),
                         lambda d=d, m=m: e.pon(d, self._c(d) - m),
                         lambda d=d, m=m: e.pon(d, self._c(d) + m))
                e.pon('LI', e.LI + e.LMX)
            e.mientras(e.LI <= e.LI1, una)
            e.pon('LJ', e.LJ + e.LMY)
        e.mientras(e.LJ <= e.LJ1, fila)

    def _baldosa(self):
        """La lista LLI en la baldosa desplazada (LTX, LTY)"""
        e = self.e
        # de 2*BQ (1/65536 px) al sesgo del pintor (1/256 px), redondeando
        cero = 2 * BQ - self.B * 256 - 128
        tope = 2 * (self.B - pintor.MARGEN)
        e.pon('LK', 0)
        e.pon('LVISTO', igual(e.LTI, 2) * igual(e.LFA, 2))

        def lado():
            e.pon('Q', e.LK * 5 + e.LLI)
            for k, (n, t) in enumerate((('X0', 'LTX'), ('Y0', 'LTY'),
                                        ('X1', 'LTX'), ('Y1', 'LTY'))):
                e.pon('T', e.lee(e.Q + k) + self._c(t))
                e.si(e.T < cero, lambda n=n: e.pon(n, 0),
                     lambda n=n: e.pon(n, (e.T - cero) // 256))
                e.si(ex(tope) < self._c(n), lambda n=n: e.pon(n, tope))

            def para_trazar():
                e.pon('FL', e.lee(e.Q + 4))
                e.pon('Q', e.LK * 5 + self.SEG2)
                for k, n in enumerate(('X0', 'Y0', 'X1', 'Y1', 'FL')):
                    e.escribe(e.Q + k, self._c(n))
            e.si(e.LVISTO, para_trazar, self.arista)
            e.pon('LK', e.LK + 1)
        e.mientras(e.LK < e.LNL, lado)

        def traza():
            e.pon('BASE', self.SEG2)
            e.pon('NT', e.LNL)
            e.si(e.DEF, self._a_la_pluma)
            self._traza_lista()
            self._trazo_nuevo()
        e.si(e.LVISTO, traza)
        e.si(e.LSU * igual(e.LFA, 2), lambda: (
            e.pon('REGLA', e.LVE), self.pinta()))
