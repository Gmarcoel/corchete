"""Lee del PDF funciones y espacios de color para `funcion_bf`.

Trabaja a peticiones: tras `pide_*` y cada `avanza`, FLPI dice qué hace falta
  1  el byte de la posición FLPOS, en FNBY (256 si se acaba el fichero)
  2  la posición del contenido del objeto FLNUM, en FLPOS (0 si no está)
  3  el stream del diccionario FLPOS, octeto a octeto con `octeto_leido`
  0  nada más: ya está
Un valor se lee como una lista plana de elementos (clase, valor, posición); lo
que lleva dentro se apunta por su posición y se lee después, con una pila de
tareas en vez de recursión.
"""
from puro import ex, igual

import funcion_bf as fb
import lotes_bf
from funcion_bf import CLAVES, NODO, UNO, resumen

MAX_ELEM = 32_768       # /Encode de una función de 16384 tramos
MAX_TAREAS = MAX_ELEM // 2 + 200
MAX_PASOS = 100_000     # tareas por carga: /Functions que se contienen
MAX_SALTOS = 16         # referencias a referencias
# los de un /Decode: de las entradas pasan a las salidas, que aún no hacen falta
MAX_VALORES = 2 * fb.MAX_COMP + 4

EL = fb.CABEZA                  # elementos: clase, valor, posición
TA = EL + 3 * MAX_ELEM          # tareas: código, posición, dos datos
PD = TA + 4 * MAX_TAREAS        # /Decode de una imagen: principio y largo
CABEZA = PD + 2 * fb.MAX_COMP
CUPO = CABEZA + 100_000         # lo que guardan los colores
CUPO_SOMBRA = CUPO + 3_000_000  # y un sombreado
TOTAL = CUPO_SOMBRA + lotes_bf.TOTAL    # y sus tiras

(NUM, NOMBRE, PALABRA, CADENA, ABRE, CIERRA, ABRE_D, CIERRA_D, FIN,
 REF) = range(1, 11)
(FUNCION, NUMEROS, HIJAS, LISTA, ESPACIO, CUENTA, VALORES, TABLA,
 DATOS, PERFIL, IGUALES) = range(1, 12)

FAMILIAS = {
    fb.GRIS: ('DeviceGray', 'G'), fb.RGB: ('DeviceRGB', 'RGB'),
    fb.CMYK: ('DeviceCMYK', 'CMYK'), fb.CALGRIS: ('CalGray',),
    fb.CALRGB: ('CalRGB',), fb.LAB: ('Lab',), fb.INDEXADO: ('Indexed', 'I'),
    fb.TINTA: ('Separation', 'DeviceN'), fb.ICC: ('ICCBased',),
    fb.PATRON: ('Pattern',)}
_COMPS = {fb.CMYK: 4, fb.RGB: 3, fb.CALRGB: 3, fb.LAB: 3}

NOMBRES = fb.NOMBRES + (
    ['FL' + s for s in ('PI', 'POS', 'NUM', 'TAB')]
    # /DefaultGray, /DefaultRGB y /DefaultCMYK, y si ya se ha puesto alguno
    + ['FLD' + s for s in 'GRCS']
    + ['FLI', 'FLJ', 'FLIG']                # dos hijas que se comparan
    # palabras: estado, el que había, si se gasta el byte, si es regular
    + ['FT' + s for s in ('S', 'A', 'C', 'R', 'T', 'I', 'N', 'F', 'D', 'G',
                          'H', 'P', 'X', 'O', 'K', 'V')]
    # valor en curso y tarea
    + ['FV' + s for s in ('N', 'D', 'C', 'P', 'S', 'I', 'E', 'K', 'L')]
    + ['FP' + s for s in ('N', 'C', 'Q', 'A', 'B', 'X')]
    # sombreado: su lista y su espacio, y lo guardado del otro banco
    + ['FSLIS', 'FSESP', 'FSVA', 'FSUL', 'FSMO']
    + ['FSD%d' % i for i in range(6)]        # /Decode de los colores
    # imagen: espacio, componentes, valor máximo, muestras, índice y color
    + ['FG' + s for s in 'ENMKIC']
    + ['FNSM'])                             # el color no deja marca
if len(NOMBRES) % 2:
    NOMBRES.append('FLPAR')


class Lectura(fb.Funciones):
    cabeza = CABEZA

    def __init__(self, e, base):
        super().__init__(e, base, CUPO)
        self.banco, self.tope = base + CUPO, base + CUPO_SOMBRA
        self.LO = CUPO_SOMBRA

    # --- peticiones ---
    def arranca(self):
        """Al empezar la página"""
        for n in ('FNAL', 'FNDN', 'FLPI', 'FSVA', 'FSLIS', 'FSESP'):
            self.e.pon(n, 0)
        self.vacia()

    def _empieza(self):
        e = self.e
        e.pon('FPN', 0)
        e.pon('FPX', 0)
        e.pon('FLDS', 0)

    def _tarea(self, codigo, pos, a=0, b=0):
        """Se hará antes que las que ya hubiera"""
        e = self.e

        def cabe():
            e.pon('FVL', e.FPN * 4 + (self.B + TA))
            for i, v in enumerate((codigo, pos, a, b)):
                e.escribe(e.FVL + i, v)
            e.pon('FPN', e.FPN + 1)
        e.si(e.FPN < MAX_TAREAS, cabe)

    def _guardado(self, celda, carga):
        """celda = lo que se cargó desde FNPOS, o lo carga"""
        e = self.e
        e.pon('FLPI', 0)
        self.busca()

        def falta():
            self._empieza()
            carga()
            e.pon(celda, e.FNLIS if celda == 'FNLIS' else e.FNESP)
            self._sigue()
        e.si(e.FNVAL, lambda: e.pon(celda, e.FNVAL), falta)

    def pide_color(self):
        """FNESP = el espacio de color escrito en FNPOS"""
        def carga():
            e = self.e
            self.abre_espacio()
            self._tarea(ESPACIO, e.FNPOS)
            # el que sustituye a otro no se sustituye por dentro
            e.pon('FLDS', igual(e.FNPOS, e.FLDG) + igual(e.FNPOS, e.FLDR)
                  + igual(e.FNPOS, e.FLDC))
        self._guardado('FNESP', carga)

    def pone_defectos(self):
        """FPA, FPB y FPC: dónde están los /Default* de los recursos"""
        e = self.e

        def cambian():
            e.pon('FLDG', e.FPA)
            e.pon('FLDR', e.FPB)
            e.pon('FLDC', e.FPC)
            self.vacia()
        e.si(1 - igual(e.FPA, e.FLDG) * igual(e.FPB, e.FLDR)
             * igual(e.FPC, e.FLDC), cambian)

    def pide_funcion(self):
        """FNLIS = la función, o matriz de ellas, escrita en FNPOS"""
        def carga():
            self.apunta_lista()
            self._tarea(LISTA, self.e.FNPOS, self.e.FNLIS)
        self._guardado('FNLIS', carga)

    def pide_sombra(self):
        """FSESP y FSLIS (0 si no hay): un sombreado con el espacio en FNPOS y
        la /Function en FNVAL (0 si no lleva)"""
        e = self.e
        self._empieza()
        e.pon('FSVA', e.FNAL)
        e.pon('FNAL', self.banco)
        e.pon('FNFI', self.tope)
        e.pon('FSLIS', 0)
        # ni tiras ni tramo del anterior
        for n in ('FQFU', 'FQC', 'FQK', 'FQQN'):
            e.pon(n, 0)
        self._olvida_ultimo()

        def funcion():
            self.apunta_lista()
            e.pon('FSLIS', e.FNLIS)
            self._tarea(LISTA, e.FNVAL, e.FNLIS)
        e.si(e.FNVAL, funcion)
        self.abre_espacio()
        e.pon('FSESP', e.FNESP)
        e.si(e.FNPOS, lambda: self._tarea(ESPACIO, e.FNPOS))
        self._sigue()

    def pide_valores(self):
        """Los números escritos en FNPOS, a las entradas"""
        self._empieza()
        self._tarea(VALORES, self.e.FNPOS)
        self._sigue()

    # --- tareas ---
    def _sigue(self):
        """La siguiente tarea"""
        e = self.e
        e.pon('FLPI', 4)

        def saca():
            e.pon('FPN', e.FPN - 1)
            e.pon('FPX', e.FPX + 1)
            e.pon('FVL', e.FPN * 4 + (self.B + TA))
            for i, n in enumerate(('FPC', 'FPQ', 'FPA', 'FPB')):
                e.pon(n, e.lee(e.FVL + i))
            e.pon('FLTAB', 0)
            e.pon('FVS', 0)
            e.si(igual(e.FPC, DATOS), datos, lambda: e.si(
                igual(e.FPC, PERFIL), self.perfil, lambda: e.si(
                    igual(e.FPC, IGUALES), iguales, self._lee_en(e.FPQ))))

            def tabla():
                e.pon('FLTAB', 1)
                e.escribe(e.FPA + 3, e.FPB)
                e.escribe(e.FPA + 4, e.FNAL)
            e.si(igual(e.FPC, TABLA), tabla)

        def iguales():
            e.mientras(ex(1) < e.FPB, lambda: (
                e.pon('FPB', e.FPB - 1),
                e.escribe(e.FPA + e.FPB, e.lee(e.FPA))))

        def datos():
            """el stream, si la función es de las que lo llevan"""
            e.pon('FNND', e.FPA)
            e.pon('FENO', e.FNND)
            e.pon('FVK', UNO)
            e.si(self._num('FunctionType'),
                 lambda: e.pon('FVK', self._val('FunctionType')))
            e.si(igual(e.FVK, 0) + igual(e.FVK, 4 * UNO), lambda: (
                self.abre_datos(), e.pon('FLPOS', e.FPQ), e.pon('FLPI', 3)))

        def acaba():
            e.pon('FLPI', 0)

            def vuelve():
                e.pon('FNAL', e.FSVA)
                e.pon('FNFI', self.fin)
                e.pon('FSVA', 0)
            e.si(e.FSVA, vuelve)
        e.mientras(igual(e.FLPI, 4), lambda: e.si(
            e.FPN * (e.FPX < MAX_PASOS) * (e.FNAL < e.FNFI), saca, acaba))

    def _lee_en(self, pos):
        e = self.e
        return lambda: (e.pon('FLPOS', pos), self._valor_nuevo())

    def _valor_nuevo(self):
        for n in ('FTS', 'FVN', 'FVD', 'FVC', 'FVP'):
            self.e.pon(n, 0)
        self.e.pon('FLPI', 1)

    def avanza(self):
        """Ya está lo que pedía FLPI"""
        e = self.e
        e.pon('FVK', e.FLPI)

        def stream():
            e.si(igual(e.FLTAB, 0), self.cierra_datos)
            e.si(igual(e.FLTAB, 2), self.cierra_perfil)
            self._sigue()
        e.si(igual(e.FVK, 1), self._byte, lambda: e.si(
            igual(e.FVK, 2),
            lambda: e.si(e.FLPOS, self._valor_nuevo, self._sigue), stream))

    def octeto_leido(self):
        e = self.e
        e.si(igual(e.FLTAB, 2), self.octeto_perfil,
             lambda: e.si(e.FLTAB, self.tabla, self.octeto))

    # --- palabras ---
    # FTS: 0 entre palabras, 1 nombre, 2 número, 3 cadena, 4 `<`, 5 `>`,
    # 6 palabra, 7 hexadecimal, 9 comentario
    def _byte(self):
        e = self.e
        c = e.FNBY
        e.pon('FTA', e.FTS)
        e.pon('FTC', 1)
        e.pon('FTT', 0)
        e.pon('FTR', (ex(32) < c) * (c < 256))
        for k in b'()<>[]{}/%':
            e.si(igual(c, k), lambda: e.pon('FTR', 0))
        for s, f in ((0, self._entre), (1, self._en_nombre),
                     (2, self._en_numero), (3, self._en_cadena),
                     (4, self._en_menor), (5, self._en_mayor),
                     (6, self._en_nombre), (7, self._en_hexa),
                     (9, self._en_comentario)):
            e.si(igual(e.FTA, s), f)
        e.pon('FLPOS', e.FLPOS + e.FTC)
        e.si(e.FTT, self._palabra)

    def _ficha(self, t):
        self.e.pon('FTT', t)
        self.e.pon('FTS', 0)

    def _entre(self):
        e = self.e
        c = e.FNBY
        e.pon('FTI', e.FLPOS)
        e.si(e.FTR, lambda: (e.pon('FTH', 0), self._regular()))
        for k, s in ((37, 9), (47, 1), (40, 3), (60, 4), (62, 5)):
            e.si(igual(c, k), lambda s=s: e.pon('FTS', s))
        e.pon('FTX', 0)
        e.pon('FTP', 1)
        e.si(igual(c, 47), lambda: e.pon('FTH', 0))
        e.si(igual(c, 91), lambda: e.pon('FTT', ABRE))
        e.si(igual(c, 93), lambda: e.pon('FTT', CIERRA))
        e.si(igual(c, 256), lambda: e.pon('FTT', FIN))

    def _regular(self):
        """Primer carácter de un número o de una palabra"""
        e = self.e
        c = e.FNBY
        for n in 'NFDG':
            e.pon('FT' + n, 0)
        e.si(igual(c, 43) + (ex(44) < c) * (c < 58),
             lambda: (e.pon('FTS', 2), self._cifra()),
             lambda: (e.pon('FTS', 6), e.pon('FTH', c)))

    def _cifra(self):
        """FTN la parte entera, FTF los decimales y FTD, uno más de cuántos"""
        e = self.e
        c = e.FNBY
        e.si(igual(c, 45), lambda: e.pon('FTG', 1))
        e.si(igual(c, 46), lambda: e.si(1 - (ex(0) < e.FTD),
                                        lambda: e.pon('FTD', 1)))

        def entera():
            e.si(e.FTN < (1 << 31) // 10,
                 lambda: e.pon('FTN', e.FTN * 10 + (c - 48)),
                 lambda: e.pon('FTN', (1 << 31) - 2))

        def decimal():
            e.si(e.FTD < 10, lambda: (e.pon('FTF', e.FTF * 10 + (c - 48)),
                                      e.pon('FTD', e.FTD + 1)))
        e.si((ex(47) < c) * (c < 58),
             lambda: e.si(e.FTD, decimal, entera))

    def _en_numero(self):
        e = self.e

        def acaba():
            e.pon('FTC', 0)
            e.pon('FTK', 1)
            e.si(e.FTD, lambda: e.pon('FTD', e.FTD - 1))
            e.mientras(e.FTD, lambda: (e.pon('FTK', e.FTK * 10),
                                       e.pon('FTD', e.FTD - 1)))
            e.pon('FTV', e.FTN * UNO + (e.FTF * UNO + e.FTK // 2) // e.FTK)
            e.si(e.FTG * (ex(0) < e.FTV), lambda: self._neg('FTV'))
            self._ficha(NUM)
        e.si(e.FTR, self._cifra, acaba)

    def _en_nombre(self):
        e = self.e

        def acaba():
            e.pon('FTC', 0)
            e.pon('FTV', e.FTH)
            e.si(igual(e.FTA, 1), lambda: self._ficha(NOMBRE),
                 lambda: self._ficha(PALABRA))
        e.si(e.FTR, lambda: e.pon('FTH', (e.FTH * 31 + e.FNBY) % 1048573),
             acaba)

    def _en_comentario(self):
        e = self.e
        c = e.FNBY
        e.si(igual(c, 10) + igual(c, 13) + igual(c, 256),
             lambda: (e.pon('FTS', 0), e.pon('FTC', 0)))

    def _en_menor(self):
        e = self.e
        e.si(igual(e.FNBY, 60), lambda: self._ficha(ABRE_D),
             lambda: (e.pon('FTS', 7), e.pon('FTC', 0)))

    def _en_mayor(self):
        e = self.e
        e.si(igual(e.FNBY, 62), lambda: self._ficha(CIERRA_D),
             lambda: (e.pon('FTS', 0), e.pon('FTC', 0)))

    def _de_cadena(self, v):
        """Un byte de una cadena; solo interesan los de la tabla"""
        e = self.e
        e.si(e.FLTAB, lambda: self._mete(v))

    def _en_hexa(self):
        """FTX: la cifra alta que espera, más uno"""
        e = self.e
        c = e.FNBY
        e.pon('FTK', 16)
        for a, b, v in ((48, 57, 0), (65, 70, 10), (97, 102, 10)):
            e.si((ex(a - 1) < c) * (c < b + 1),
                 lambda a=a, v=v: e.pon('FTK', c - a + v))

        def cifra():
            e.si(e.FTX, lambda: (
                self._de_cadena((e.FTX - 1) * 16 + e.FTK), e.pon('FTX', 0)),
                lambda: e.pon('FTX', e.FTK + 1))
        e.si(e.FTK < 16, cifra)

        def acaba():
            e.si(e.FTX, lambda: self._de_cadena((e.FTX - 1) * 16))
            self._ficha(CADENA)
        e.si(igual(c, 62), acaba)
        e.si(igual(c, 256), lambda: self._ficha(FIN))

    def _en_cadena(self):
        """FTX: 1 tras la barra, 2 en octal, 3 tras un retorno de carro"""
        e = self.e
        c = e.FNBY
        e.pon('FTK', e.FTX)

        def otra_vez():
            e.pon('FTX', 0)
            e.pon('FTC', 0)

        def normal():
            def cierra():
                e.pon('FTP', e.FTP - 1)
                e.si(e.FTP, lambda: self._de_cadena(41),
                     lambda: self._ficha(CADENA))

            def otro():
                e.si(igual(c, 40), lambda: e.pon('FTP', e.FTP + 1))
                e.si(igual(c, 13), lambda: (self._de_cadena(10),
                                            e.pon('FTX', 3)),
                     lambda: self._de_cadena(c))
            e.si(igual(c, 92), lambda: e.pon('FTX', 1),
                 lambda: e.si(igual(c, 41), cierra, otro))

        def barra():
            e.pon('FTX', 0)
            e.pon('FTO', c)
            for a, b in zip(b'nrtbf', b'\n\r\t\b\f'):
                e.si(igual(c, a), lambda b=b: e.pon('FTO', b))
            e.si((ex(47) < c) * (c < 56),
                 lambda: (e.pon('FTO', c - 48), e.pon('FTD', 1),
                          e.pon('FTX', 2)),
                 lambda: e.si(igual(c, 13), lambda: e.pon('FTX', 3),
                              lambda: e.si(1 - igual(c, 10),
                                           lambda: self._de_cadena(e.FTO))))

        def octal():
            e.si((ex(47) < c) * (c < 56) * (e.FTD < 3),
                 lambda: (e.pon('FTO', e.FTO * 8 + (c - 48)),
                          e.pon('FTD', e.FTD + 1)),
                 lambda: (self._de_cadena(e.FTO % 256), otra_vez()))
        e.si(igual(c, 256), lambda: self._ficha(FIN), lambda: (
            e.si(igual(e.FTK, 0), normal), e.si(igual(e.FTK, 1), barra),
            e.si(igual(e.FTK, 2), octal),
            e.si(igual(e.FTK, 3), lambda: (
                e.pon('FTX', 0),
                e.si(1 - igual(c, 10), otra_vez)))))

    # --- valores ---
    def _elem(self, i, campo):
        return self.e.lee(ex(i) * 3 + (self.B + EL + campo))

    def _apunta(self):
        """Un elemento más"""
        e = self.e

        def cabe():
            e.pon('FVL', e.FVN * 3 + (self.B + EL))
            e.escribe(e.FVL, e.FTT)
            e.escribe(e.FVL + 1, e.FTV)
            e.escribe(e.FVL + 2, e.FTI)
            e.pon('FVN', e.FVN + 1)
        e.si(e.FVN < MAX_ELEM, cabe)

    def _palabra(self):
        """Una palabra completa, FTT, que empieza en FTI"""
        e = self.e
        t = e.FTT
        e.pon('FVE', 0)         # 1 = se acabó el valor

        def abre():
            e.pon('FTV', 0)
            e.si(e.FVD, lambda: e.si(igual(e.FVD, 1), self._apunta),
                 lambda: e.si(e.FVN, lambda: e.pon('FVE', 1), lambda: (
                     e.pon('FVC', t), e.pon('FVP', e.FTI))))
            e.pon('FVD', e.FVD + 1)

        def cierra():
            e.si(e.FVD, lambda: e.pon('FVD', e.FVD - 1))
            e.si(igual(e.FVD, 0), lambda: e.pon('FVE', 1))

        es_r = igual(t, PALABRA) * igual(e.FTV, ord('R'))

        def referencia():
            """los dos últimos números son `N G R`"""
            e.pon('FVN', e.FVN - 1)
            e.escribe((e.FVN - 1) * 3 + (self.B + EL), REF)

        def suelto():
            def nuevo():
                e.si(igual(e.FVN, 0) + igual(t, NUM), self._apunta)
                e.si(1 - igual(t, NUM), lambda: e.pon('FVE', 1))
            e.si(igual(e.FVN, 2), lambda: e.pon('FVE', es_r + 1), nuevo)

        def otro():
            e.si(igual(e.FVD, 0), suelto)
            e.si(igual(e.FVD, 1), lambda: e.si(
                es_r * (ex(1) < e.FVN), referencia, self._apunta))
        e.si(igual(t, FIN), lambda: e.pon('FVE', 1),
             lambda: e.si(igual(t, ABRE) + igual(t, ABRE_D), abre,
                          lambda: e.si(igual(t, CIERRA) + igual(t, CIERRA_D),
                                       cierra, otro)))

        def sigue_ref():
            e.pon('FVS', e.FVS + 1)
            e.pon('FLNUM', self._elem(0, 1) // UNO)
            e.pon('FLPOS', 0)
            e.si(e.FVS < MAX_SALTOS, lambda: e.pon('FLPI', 2), self._sigue)
        e.si(igual(e.FVE, 2), sigue_ref)
        e.si(igual(e.FVE, 1), self._valor)

    def _valor(self):
        """Ya está el valor de la tarea FPC"""
        e = self.e
        # de un número suelto sobra lo que venga detrás
        e.si(igual(e.FVC, 0) * (ex(1) < e.FVN), lambda: e.pon('FVN', 1))
        e.pon('FLPI', 0)
        for k, f in ((FUNCION, self._en_funcion), (NUMEROS, self._en_numeros),
                     (HIJAS, self._en_hijas), (LISTA, self._en_lista),
                     (ESPACIO, self._en_espacio), (VALORES, self._en_valores),
                     (TABLA, self._en_tabla),
                     (CUENTA, lambda: e.escribe(e.FPA + 2, e.FVN))):
            e.si(igual(e.FPC, k), f)
        e.si(igual(e.FLPI, 0), self._sigue)

    def _cada(self, cuerpo, tope=MAX_ELEM, paso=1):
        """cuerpo() con FVI en cada elemento"""
        e = self.e
        e.pon('FVI', 0)
        e.mientras((e.FVI < e.FVN) * (e.FVI < tope),
                   lambda: (cuerpo(), e.pon('FVI', e.FVI + paso)))

    def _nodo(self):
        """FNND = nodo en blanco"""
        e = self.e
        e.pon('FNND', e.FNAL)
        e.pon('FVI', 0)
        e.mientras(e.FVI < NODO, lambda: (self._mete(0),
                                          e.pon('FVI', e.FVI + 1)))

    def _en_funcion(self):
        """Diccionario de una función, de un perfil o de un espacio con blanco;
        FPA, dónde apuntar el nodo, y FPB, si interesa el stream"""
        e = self.e

        def clave():
            e.pon('FVK', 0)
            for i, n in enumerate(CLAVES):
                e.si(igual(self._elem(e.FVI, 1), resumen(n)),
                     lambda i=i: e.pon('FVK', i + 1))
            e.si(e.FVK, lambda: e.si(
                igual(e.FVK, CLAVES.index('Functions') + 1),
                lambda: self._tarea(HIJAS, self._elem(e.FVI + 1, 2), e.FNND),
                lambda: self._tarea(NUMEROS, self._elem(e.FVI + 1, 2), e.FNND,
                                    e.FVK - 1)))

        def haz():
            self._nodo()
            e.escribe(e.FPA, e.FNND)
            # la última: la clase de función se sabe por sus claves
            e.si(igual(e.FPB, 1), lambda: self._tarea(DATOS, e.FVP, e.FNND))
            # el de un perfil lo pide luego `perfil`
            e.si(igual(e.FPB, 2), lambda: e.escribe(
                e.FNND + 2 * fb.DATOS, e.FVP))
            self._cada(clave, paso=2)
        e.si(igual(e.FVC, ABRE_D), haz)

    def _en_numeros(self):
        e = self.e
        e.pon('FNND', e.FPA)
        e.pon('FNCLA', e.FPB)
        self.clave()

        def uno():
            e.pon('FNVAL', 0)
            e.si(igual(self._elem(e.FVI, 0), NUM),
                 lambda: e.pon('FNVAL', self._elem(e.FVI, 1)))
            self.numero()
        self._cada(uno)

    def _en_hijas(self):
        e = self.e
        e.pon('FNND', e.FPA)
        e.pon('FNCLA', CLAVES.index('Functions'))
        self.clave()

        def misma(j):
            """FLIG = la FVI y la j son el mismo objeto"""
            e.pon('FLJ', self.B + EL + ex(j) * 3)
            e.pon('FLI', self.B + EL + e.FVI * 3)
            e.pon('FLIG', igual(e.lee(e.FLI), REF))
            e.si(e.FLIG, lambda: e.pon('FLIG', igual(e.lee(e.FLJ), REF)))
            e.si(e.FLIG, lambda: (
                e.pon('FLI', e.lee(e.FLI + 1)), e.pon('FLJ', e.lee(e.FLJ + 1)),
                e.pon('FLIG', igual(e.FLI, e.FLJ))))

        def otra():
            # las que siguen y son el mismo objeto comparten el nodo
            e.pon('FVK', 1)
            e.pon('FVE', e.FVI + 1 < e.FVN)
            e.mientras(e.FVE, lambda: (
                misma(e.FVI + e.FVK),
                e.pon('FVK', e.FVK + e.FLIG),
                e.pon('FVE', e.FLIG * (e.FVI + e.FVK < e.FVN))))
            e.si(ex(1) < e.FVK, lambda: self._tarea(IGUALES, 0, e.FNAL - 1,
                                                    e.FVK))
            self._tarea(FUNCION, self._elem(e.FVI, 2), e.FNAL - 1, 1)

        def una():
            e.pon('FNVAL', 0)
            self.numero()
            e.pon('FLIG', 0)
            e.si(e.FVI, lambda: misma(e.FVI - 1))
            e.si(1 - e.FLIG, otra)
        self._cada(una)

    def _en_lista(self):
        """Una función, o una por componente"""
        e = self.e

        def varias():
            self._cada(lambda: (
                e.escribe(e.FPA + 1 + e.FVI, 0),
                e.escribe(e.FPA, e.FVI + 1),
                self._tarea(FUNCION, self._elem(e.FVI, 2),
                            e.FPA + 1 + e.FVI, 1)), fb.MAX_COMP)

        def una():
            e.escribe(e.FPA + 1, 0)
            e.escribe(e.FPA, 1)
            self._tarea(FUNCION, e.FVP, e.FPA + 1, 1)
        e.si(igual(e.FVC, ABRE), varias)
        e.si(igual(e.FVC, ABRE_D), una)

    def _en_espacio(self):
        """Un nombre o una matriz que empieza por el nombre de la familia"""
        e = self.e
        e.pon('FNCLA', fb.NADA)

        def familia():
            for k, ns in FAMILIAS.items():
                for n in ns:
                    e.si(igual(self._elem(0, 1), resumen(n)),
                         lambda k=k: e.pon('FNCLA', k))
        e.si((ex(0) < e.FVN) * igual(self._elem(0, 0), NOMBRE), familia)
        # lo que cada familia lleva detrás del nombre
        e.pon('FNOK', 1)
        for ks, n in (((fb.ICC, fb.LAB, fb.CALRGB, fb.CALGRIS), 2),
                      ((fb.INDEXADO, fb.TINTA), 4)):
            for k in ks:
                e.si(igual(e.FNCLA, k), lambda n=n: e.si(
                    e.FVN < n, lambda: e.pon('FNOK', 0)))

        def sustituto():
            """§8.6.5.6, también para la base y el alternativo"""
            e.pon('FVK', 0)
            for k, n in ((fb.GRIS, 'FLDG'), (fb.RGB, 'FLDR'),
                         (fb.CMYK, 'FLDC')):
                e.si(igual(e.FNCLA, k),
                     lambda n=n: e.pon('FVK', getattr(e, n)))
            e.si(e.FVK, lambda: (e.pon('FLDS', 1), e.pon('FNOK', 0),
                                 self._tarea(ESPACIO, e.FVK)))
        e.si(igual(e.FLDS, 0), sustituto)
        e.si(e.FNOK * (e.FNCLA < fb.NADA), self._etapa_leida)

    def _etapa_leida(self):
        e = self.e
        e.pon('FNNE', 1)
        for k, n in _COMPS.items():
            e.si(igual(e.FNCLA, k), lambda n=n: e.pon('FNNE', n))
        e.pon('FVK', e.FNCLA)
        e.pon('FVL', e.FNET)
        self.etapa()
        e.pon('FVE', e.FNLIS)
        # `_tarea` usa FVL: la etapa se guarda en FPA
        e.pon('FPA', e.FVL)

        def base(i):
            """el espacio de debajo, si caben más pasos"""
            e.si(e.FNOK, lambda: self._tarea(ESPACIO, self._elem(i, 2)))

        def dicc(i, datos):
            e.escribe(e.FVE, 1)
            e.escribe(e.FVE + 1, 0)
            self._tarea(FUNCION, self._elem(i, 2), e.FVE + 1, datos)

        def indexado():
            base(1)
            e.pon('FTV', self._elem(2, 1) // UNO)
            e.si(ex(255) < e.FTV, lambda: e.pon('FTV', 255))
            self._tarea(TABLA, self._elem(3, 2), e.FPA, e.FTV)

        def tinta():
            e.escribe(e.FPA + 3, igual(self._elem(1, 0), NOMBRE)
                      * igual(self._elem(1, 1), resumen('None')))
            base(2)
            dicc(3, 1)
            e.si(1 - igual(self._elem(1, 0), NOMBRE), lambda: self._tarea(
                CUENTA, self._elem(1, 2), e.FPA))
        for k in (fb.LAB, fb.CALRGB, fb.CALGRIS):
            e.si(igual(e.FVK, k), lambda: dicc(1, 0))
        e.si(igual(e.FVK, fb.ICC),
             lambda: (self._tarea(PERFIL, 0, e.FPA), dicc(1, 2)))
        e.si(igual(e.FVK, fb.INDEXADO), indexado)
        e.si(igual(e.FVK, fb.TINTA), tinta)
        e.si(igual(e.FVK, fb.PATRON) * (ex(1) < e.FVN), lambda: base(1))

    def _en_valores(self):
        e = self.e
        self._cada(lambda: e.escribe(self._dir(fb.VE, e.FVI),
                                     self._elem(e.FVI, 1)), MAX_VALORES)

    def _en_tabla(self):
        """La cadena ya se guardó según venía; si es un stream, se pide"""
        e = self.e
        e.si(igual(e.FVC, ABRE_D),
             lambda: (e.pon('FLPOS', e.FVP), e.pon('FLPI', 3)))

    # --- uso ---
    def entrada(self):
        """La entrada FNCLA = FNVAL"""
        self.e.escribe(self._dir(fb.VE, self.e.FNCLA), self.e.FNVAL)

    def operando(self):
        """El operando FNCLA (0 es el último) de FNNE = FNVAL, en 1/10^8 y con
        el signo en el bit bajo"""
        e = self.e
        e.pon('FEX', e.FNVAL // 2)
        e.pon('FES', e.FNVAL % 2)
        e.si(ex(10 ** 13) < e.FEX, lambda: e.pon('FEX', 10 ** 13))
        e.pon('FEX', e.FEX // 10 ** 8 * UNO
              + (e.FEX % 10 ** 8 * UNO + 5 * 10 ** 7) // 10 ** 8)
        e.si(e.FES * (ex(0) < e.FEX), lambda: self._neg('FEX'))
        e.si(e.FNCLA < e.FNNE, lambda: e.escribe(
            self._dir(fb.VE, e.FNNE - 1 - e.FNCLA), e.FEX))

    def operando_partido(self):
        """Lo mismo con el signo en FPA, el entero en FPB y los centésimos en
        FPC"""
        e = self.e
        e.pon('FNVAL', (e.FPB * 10 ** 8 + e.FPC * 10 ** 6) * 2 + e.FPA)
        self.operando()

    def inicial(self):
        """Entradas: el color con el que empieza el espacio FNESP"""
        e = self.e
        self.componentes_espacio()
        c = e.lee(e.FNET)
        e.pon('FEX', igual(c, fb.TINTA) * UNO)
        e.pon('FEI', 0)
        e.mientras(e.FEI < e.FNNE, lambda: (
            e.escribe(self._dir(fb.VE, e.FEI), e.FEX),
            e.pon('FEI', e.FEI + 1)))
        e.si(igual(c, fb.CMYK),
             lambda: e.escribe(self._dir(fb.VE + 3), UNO))

    def color(self):
        """Las entradas en el espacio FNESP -> FKR, FKG, FKB"""
        e = self.e
        e.pon('FNLIS', 0)
        e.pon('FNSM', igual(e.lee(e.FNESP), fb.TINTA) * e.lee(e.FNESP + 3))
        self.resuelve()

    def sombra(self):
        """Las entradas por la función del sombreado, y a su espacio.  Con
        FQQN, por tiras: ver lotes_bf"""
        e = self.e
        e.pon('FQFA', 0)
        e.si(e.FQQN, lambda: self.empieza_tira(fb.CODIGOS))
        e.pon('FQSI', 1)

        def uno():
            e.pon('FQSI', 0)
            e.pon('FNLIS', e.FSLIS)
            e.pon('FNESP', e.FSESP)
            self.resuelve()
            e.si(e.FQFA, self.sigue_tira)
        e.mientras(e.FQSI, uno)
        e.pon('FQQN', 0)

    def clase_sombra(self):
        """FNOK = la función vale, con los FNVAL números de /Domain; FNNE = componentes del espacio (0 si no se
        conoce) y FSMO, cómo se lleva sin función el color de una malla: 0 lo
        convierte ella, 1 un número por píxel, 2 dos o tres bytes, 3 se
        convierte en cada vértice"""
        e = self.e
        e.pon('FNESP', e.FSESP)
        self.componentes_espacio()
        c = e.lee(e.FNET)
        e.si(igual(c, fb.NADA), lambda: e.pon('FNNE', 0))
        e.pon('FSMO', 0)
        e.si(1 - ((c < fb.CALGRIS) + igual(c, fb.ICC) + igual(c, fb.NADA)),
             lambda: e.si(e.FNNE < 2, lambda: e.pon('FSMO', 1),
                          lambda: e.si(e.FNNE < 4, lambda: e.pon('FSMO', 2),
                                       lambda: e.pon('FSMO', 3))))
        e.pon('FNOK', 0)
        e.si(e.FSLIS, lambda: e.si(e.lee(e.FSLIS), lambda: e.pon(
            'FENO', e.lee(e.FSLIS + 1)), lambda: e.pon('FENO', 0)),
             lambda: e.pon('FENO', 0))
        e.si(e.FENO, lambda: e.pon('FNOK', igual(self._num('Domain'), e.FNVAL)
                                   + igual(self._num('Domain'), 0)))

    def imagen_espacio(self):
        """Las muestras de una imagen, de 0 a FNVAL, son del espacio FNESP.
        FNNE = componentes, 0 si no se conoce, y /Decode, el que toca."""
        e = self.e
        e.pon('FGE', e.FNESP)
        e.pon('FGM', e.FNVAL)
        self.componentes_espacio()
        c = e.lee(e.FNET)
        e.si(igual(c, fb.NADA) + (ex(fb.MAX_COMP) < e.FNNE),
             lambda: e.pon('FNNE', 0))
        e.pon('FGN', e.FNNE)

        def par(i, a, b):
            e.escribe(self._dir(PD + 2 * i), a)
            e.escribe(self._dir(PD + 2 * i + 1), b)
        self._decode_normal()

        def lab():
            par(0, 0, 100 * UNO)
            for i in (1, 2):
                par(i, fb.q(-100), 200 * UNO)
            e.pon('FENO', e.lee(e.lee(e.FNET + 1) + 1))

            def rango():
                for i in (1, 2):
                    a, b = (self._val('Range', 2 * i - 2 + k) for k in (0, 1))
                    par(i, a, b - a)
            e.si(e.FENO, lambda: e.si(ex(3) < self._num('Range'), rango))
        e.si(igual(c, fb.INDEXADO), lambda: par(0, 0, e.FGM * UNO))
        e.si(igual(c, fb.LAB), lab)

    def imagen_decode(self):
        """/Decode son los FVN números de las entradas"""
        self._decode_desde(0)

    def _decode_normal(self):
        """Todos, de 0 a 1"""
        e = self.e
        e.pon('FGI', 0)
        e.mientras(e.FGI < fb.MAX_COMP, lambda: (
            e.escribe(self._dir(PD, e.FGI * 2), 0),
            e.escribe(self._dir(PD + 1, e.FGI * 2), UNO),
            e.pon('FGI', e.FGI + 1)))

    def _decode_desde(self, antes):
        """Los pares de las FGN componentes, tras otros `antes` números"""
        e = self.e

        def uno():
            a, b = (e.lee(self._dir(fb.VE + antes + k, e.FGI * 2))
                    for k in (0, 1))
            e.escribe(self._dir(PD, e.FGI * 2), a)
            e.escribe(self._dir(PD + 1, e.FGI * 2), b - a)
            e.pon('FGI', e.FGI + 1)
        e.pon('FGI', 0)
        e.si(e.FGN * 2 + antes <= e.FVN,
             lambda: e.mientras(e.FGI < e.FGN, uno))

    def malla_decode(self):
        """Lo mismo para una malla: delante van los de las coordenadas"""
        e = self.e
        e.pon('FNESP', e.FSESP)
        self.componentes_espacio()
        e.pon('FGN', e.FNNE)
        self._decode_normal()
        self._decode_desde(4)

    def malla_vertice(self):
        """El color de un vértice: sus componentes están en las entradas, de 0
        a 1 y sin pasar por /Decode"""
        e = self.e
        e.pon('FGI', e.FGN)

        def uno():
            e.pon('FGI', e.FGI - 1)
            e.pon('FEX', e.lee(self._dir(fb.VE, e.FGI)))
            self._decodifica()
        e.mientras(e.FGI, uno)
        self.fondo()

    def _decodifica(self):
        """Entrada FGI = FEX, de 0 a 1, por su par de /Decode"""
        e = self.e
        e.pon('FEY', e.lee(self._dir(PD + 1, e.FGI * 2)))
        self._mul()
        e.escribe(self._dir(fb.VE, e.FGI),
                  e.FEX + e.lee(self._dir(PD, e.FGI * 2)))

    def imagen_color(self):
        """FGC = color de las muestras FGK, un octeto cada una: R + 2^21 G +
        2^42 B.  Si son más de siete ya están en las entradas"""
        e = self.e
        e.pon('FGI', e.FGN)

        def uno():
            e.pon('FGI', e.FGI - 1)
            e.si(ex(7) < e.FGN, lambda: e.pon(
                'FGK', e.lee(self._dir(fb.VE, e.FGI))))
            e.pon('FEX', e.FGK % 256 * UNO // e.FGM)
            e.pon('FGK', e.FGK // 256)
            self._decodifica()
        e.mientras(e.FGI, uno)
        e.pon('FNESP', e.FGE)
        self.color()
        e.pon('FGC', (e.FKB * (1 << 21) + e.FKG) * (1 << 21) + e.FKR)

    def _olvida_ultimo(self):
        self.e.pon('FSUL', 0)

    def color_malla(self):
        """El color de los tres bytes que lleva FNVAL, según FSD*"""
        e = self.e

        def calcula():
            for i in range(3):
                d0 = getattr(e, 'FSD%d' % (2 * i))
                e.pon('FEX', e.FNVAL // (1 << 8 * i) % 256 * UNO // 255)
                e.pon('FEY', getattr(e, 'FSD%d' % (2 * i + 1)) - d0)
                self._mul()
                e.escribe(self._dir(fb.VE + i), e.FEX + d0)
            self.fondo()
            e.pon('FSUL', e.FNVAL + 1)
        e.si(1 - igual(e.FSUL, e.FNVAL + 1), calcula)

    def fondo(self):
        """Las entradas, componentes ya, en el espacio del sombreado"""
        self.e.pon('FNLIS', 0)
        self.e.pon('FNESP', self.e.FSESP)
        self.resuelve()

    def transfiere(self):
        """La función FNLIS sola: su primera salida, en FKR"""
        self.e.pon('FNESP', 0)
        self.resuelve()

    # --- para quien lo engancha ---
    def trozo(self, metodo):
        """El texto de un método, con el puntero al principio y al final"""
        e = self.e
        assert e.pos == 0 and not e.out
        metodo()
        t = e.texto()
        e.out = []
        return t

    @property
    def celdas(self):
        return self.e.arena + 2 * (self.B + TOTAL) + 2
