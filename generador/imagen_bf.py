"""Imágenes en Brainfuck estándar: filtros, reducción al vuelo y pintado afín.

Decodifica cadenas de filtros (Flate, LZW, RunLength, ASCII85, ASCIIHex y, al
final, DCT) sin materializar la imagen: cada fila de muestras se reduce en cuanto
sale, por factores enteros, a un almacén del tamaño de lo que se ve en pantalla.
Después se recorre la caja del paralelogramo en pantalla y cada píxel busca en el
almacén con la matriz inversa.

Se emite con el emisor del pintor.  La entrada llega por ventanas: quien llama
rellena FUENTE y vuelve a ejecutar `corre` mientras IMPIDE valga 1.

Todo es sin signo: lo que puede bajar de cero lleva un sesgo conocido.
"""
import perfiles
import tintas
from puro import ex, igual

MAX_FILA = 262_144          # muestras y octetos por fila
MAX_ANCHO = 8192            # columnas del almacén
MAX_LADO = 1 << 24          # de la imagen: las filas largas van a trozos
ANTES = 128                 # ceros delante de una fila: lo que ocupa un píxel
VENTANA = 262_144           # octetos que llegan en cada relleno
MARGEN = 8192               # entrada que tiene que haber delante para seguir
N_TRAB = 1_500_000
MAX_ETAPAS = 6
MAX_BLOQUES = 24            # bloques de un MCU

S1, S2 = 1 << 21, 1 << 42   # carriles de verde y azul en las sumas
NADA = 1 << 62              # en vez del color, si lo tapa /Mask
P32, P48 = 1 << 32, 1 << 48
N1, N2 = 1 << 11, 1 << 4    # los dos niveles de las tablas de Flate
P17, P34, P36 = 1 << 17, 1 << 34, 1 << 36
# Tabla de Huffman del JPEG: por los 12 bits que vienen, el código; por los mismos,
# lo que ya se sabe que sale de ellos (0 = aún no se ha mirado, 1 = no cabe nada
# entero); y por 16, los códigos más largos
HUF12 = 4096
PASO_HUF = 2 * HUF12 + 65536
UNO_K = 1 << 32             # sesgo de un coeficiente antes de toparlo
P31, P52 = 1 << 31, 1 << 52
FIN_B = 128                 # avance de un fin de bloque
CERO4 = 0x8000800080008000  # cuatro coeficientes a cero
DEC_UNO = 10 ** 8           # el 1 de /Decode, y el sesgo de sus valores
DEC_CERO = 1 << 40
UNO = 1 << 28               # lado de la imagen en las coordenadas inversas
SESGO_U = 1 << 60
PRED = 1 << 20              # sesgo del predictor DC
CACHE = 65_521              # colores generales recordados: clave y color
HUELLA = 0x9E3779B97F4A7C15
SITIO = ['%s%d' % (c, k) for c in 'XY' for k in range(3)]
MUCHO = 16                  # muestras por píxel desde las que se hace la media justa
COLORES = 1_000_000         # exactos; los demás, de cuatro en cuatro niveles

CAJA = ('CX0', 'CY0', 'CX1', 'CY1')
ENTRADAS = [
    'IMW', 'IMH', 'IMCS', 'IMBPC', 'IMNC',  # CS: 1 gris 2 RGB 3 CMYK 4 paleta 5 máscara
    'IMV0',                                 # máscara: /Decode invertido
    'IMDEN', 'IMDSE',                       # hay /Decode; Separation: tinta
    # sus pares, en 1/DEC_UNO: el doble del valor, más 1 si es negativo
    *('IMD%s%d' % (x, k) for k in range(4) for x in 'AB'),
    'IMHIV', 'IMPAL',                       # paleta: último índice y posición
    'IMPCN', 'IMPCR',                       # su base, y 1 si no es una cadena PDF
    'IMNK', *('IMK%d' % i for i in range(8)),   # /Mask por color: cuántos y cuáles
    'IMDIR',                                # la fuente ya está en memoria
    'IMLP', 'IMLFIN',                       # lectura y fin de lo cargado
    'IMFPOS', 'IMFFIN',                     # posición en el fichero y fin
    'IMWPOS', 'IMWLEN',                     # ventana recién leída
    'IMCODN', 'IMPREDN', 'IMCOLN', 'IMCLSN', 'IMBPN', 'IMEARN',  # etapa que se apunta
    'IMCT',                                 # /ColorTransform + 1 (0 = no hay)
    'IMPASO',                               # 0 imagen, 1 su máscara
    'IMGEN',                                # el color lo da `funcion_lee`
    'IMGV',                                 # este píxel lo tapa /Mask
    'IMPF',                                 # tablas de su perfil (perfiles.py)
    'IMGC',                                 # y es este: R + S1 G + S2 B
    'IMMAT', 'IMMR', 'IMMG', 'IMMAZ',       # hay /Matte, y su color
    'IMZ',                                  # máscara que se pinta con un patrón
    # lo que sale no es una imagen, sino un xref stream: anchos de los campos,
    # lo que ocupa una entrada, tramos de /Index y lo que se suma al tipo
    'IMXR', 'IXW0', 'IXW1', 'IXW2', 'IXL', 'IXNT', 'IXSU',
]
SALIDAS = [
    'IMPIDE',                       # 1 hace falta otra ventana; 2 el color IMGK
    'IMGK',                         # sus componentes, un octeto cada una, o su
                                    # huella si son más de siete: ver _convierte
    # la máscara de IMZ, como figura: su nivel de recorte (0 = no hay) y su caja
    'IMZN', *('IMZ' + n for n in CAJA),
    'IMERR',                        # no se ha podido: que lo intente otro
    'IMHAY', 'IMHAYM',              # hay almacén de imagen y de máscara
]
INTERNAS = [
    'IMNET', 'IMET', 'IMCOD', 'IMEOF', 'IMTOPE', 'IMFIN', 'IMULT', 'IMLISTO', 'IMDAR',
    'IMVP', 'IMRP', 'IMROWL', 'IMLN', 'IMVT', 'IMSP', 'IMSI',
    'IMPRE', 'IMBPP', 'IMFA', 'IMFB', 'IMFT', 'IMC', 'IMN', 'IMACC',
    'IMI', 'IMJ', 'IMK', 'IMT', 'IMU', 'IMQ', 'IMA', 'IMB', 'IMP',
    'IMDX', 'IMDY',
    # fila a trozos: píxeles de cada uno (0 = entera), los ya hechos y los de este
    # y la columna en que acaba
    'IMSG', 'IMWD', 'IMWS', 'IMDE',
    'IMBITS', 'IMS', 'IMML', 'IMPT', 'IMSUB', 'IMBF', 'IMFE', 'IMSYM', 'IMLEN', 'IMDIST',
    'IMLN0', 'IMMAX', 'IMR', 'IMBIT', 'IMHL', 'IMHD',
    'IMPW', 'IMPREV', 'IMNEXT', 'IMEAR',
    'IMFX', 'IMFY', 'IMDW', 'IMDH', 'IMALM', 'IMMXV', 'IMRN', 'IMREPS', 'IMCNT',
    'IMQP', 'IMD', 'IMNX', 'IMACU', 'IMOP', 'IMNN', 'IMYCC', 'IMYK', 'IMFILY', 'IMID',
    'IMCR', 'IMCG', 'IMCB', 'IMCK', *('IMTP%d' % k for k in range(6)),
    'IMPXU', 'IMPXV', 'IMEXU', 'IMEXV', 'IMESC',
    # almacenes: imagen y máscara
    'IMAW', 'IMAH', 'IMAB', 'IMAU', 'IMAV',
    'IMMW', 'IMMH', 'IMMB', 'IMMU', 'IMMV', 'IMSOLO',
    # pintado
    'IMX0', 'IMY0', 'IMX1', 'IMY1', 'IMX2', 'IMY2', 'IMDET', 'IMDS',
    'IMUX', 'IMUY', 'IMVX', 'IMVY', 'IMU0', 'IMVV0', 'IMUU', 'IMVV', 'IMYA',
    *('IMO%s%d' % (c, k) for c in 'UV' for k in range(4)),
    *('IMO%s%d' % (c, k) for c in 'XY' for k in range(3)),
    'IMCA', 'IMCU0', 'IMCU1', 'IMCV0', 'IMCV1', 'IMCX', 'IMCY', 'IMCP',
    'IMTU', 'IMTV', 'IMLIA', 'IMLIM', 'IMSUM', 'IMSM', 'IMLIB', 'IMA0',
    # JPEG
    'IJSOF', 'IJSC', 'IJPRO', 'IJNC', 'IJHM', 'IJVM', 'IJMX', 'IJMC', 'IJMF',
    'IJDRI', 'IJRST', 'IJV', 'IJS', 'IJE', 'IJPS', 'IJD', 'IJKK', 'IJNB', 'IJB',
    'IJDC', 'IJAC', 'IJQ', 'IJPP', 'IJST', 'IJCI', 'IJNAC', 'IJLIN', 'IJLINS',
    'IJCOE', 'IJEOB', 'IJSS', 'IJSE', 'IJAH', 'IJMY', 'IJX', 'IJY', 'IJBC',
    'IJAL', 'IJADO', 'IJSIG', 'IJM', 'IJB8', 'IJACC',
    'IJPL',                                 # sus líneas van directas al almacén
    'IJP0', 'IJP1', 'IJP2', 'IJP3',
    # pintado recto: se puede, filas del almacén, columna guardada y extremos
    'IMRA', 'IMRB', 'IMRC', 'IMRI', 'IMRX', 'IMRY', 'IMRZ', 'IMRW',
    'IMRP0', 'IMRQ0', 'IMRP1', 'IMRQ1',
    # sin giro: lo es, filas de la máscara, peso de la segunda fila, y si se ve
    'IMREC', 'IMRM0', 'IMRM1', 'IMRF', 'IMVE', 'IMBOR',
    *('IJT%d' % k for k in range(64)),
    *('IJW%d' % k for k in range(8)),
    # color general: fase (1 fila, 2 tabla), índice, destino, si se espera el
    # color, cuántos van, sitio en la caché, fila lista y tablas por hacer
    *('IMG' + c for c in 'EIJWMSFT'),
    # xref: octetos de la entrada, objeto, cuántos quedan, tramo y cuentas
    *('IX' + c for c in 'KNCITVUJF'),
]
CELDAS = ENTRADAS + SALIDAS + INTERNAS
if len(CELDAS) % 2:
    CELDAS.append('IMPAR')

ZIGZAG = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33,
          40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50,
          43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39,
          46, 53, 60, 61, 54, 47, 55, 62, 63]
_CL_ORDEN = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]


class Imagen:
    """Métodos que se emiten con el emisor del pintor `pintor`.

    `base` es la arena de trabajo (`tam` celdas); `sec` la de lo que sale de una
    etapa y entra en la siguiente (`tam_sec`); `alm` la de los almacenes, que
    tienen que durar hasta el pintado (`tam_alm`); `coe` la de los coeficientes
    de un JPEG en varios barridos, cuatro por celda (`tam_coe`), que solo se usa
    dentro de una pasada.
    """

    def __init__(self, pintor, base, tam, sec, tam_sec, alm, tam_alm, coe,
                 tam_coe, xref=None, vuelta=0, entradas=0):
        self.pin, self.e = pintor, pintor.e
        self.vuelta = vuelta            # GA de perfiles.py
        self.entradas = entradas        # VE de funcion_bf.py
        c = base

        def zona(n):
            nonlocal c
            a = c
            c += n
            return a
        self.FUE = zona(VENTANA + MARGEN + 64)
        self.ETA = zona(MAX_ETAPAS * 8 + 8)
        self.LIT = zona(N1 + 288 * N2)
        self.DST = zona(N1 + 32 * N2)
        self.LARG = zona(480)
        self.LEXT = zona(32)
        self.DEXT = zona(32)
        self.CLO = zona(19)
        self.LZW = zona(4100)
        self.CT = zona(1024)
        self.CTY = zona(3 * 768)        # YCCK: de cada tinta, desde -256
        self.QT = zona(256)
        self.COEF = zona(64 + 32)       # lo que se salga del bloque, detrás
        self.JC = zona(4 * 8)           # h v tq td ta plano ancho predictor
        self.JE = zona(4 * 8)           # h, v y lado del bloque según se saca
        self.JX = zona(4 * 8)           # coeficientes, bloques por fila y cuántos
        #                                 hay a lo ancho y a lo alto, id, si va en
        #                                 el barrido, avance por MCU y por fila
        self.BL = zona(MAX_BLOQUES * 4)     # componente, sitio, paso, coeficientes
        self.POT = zona(17)
        self.xref = xref                # sus tablas: tramos, valores y tipos
        self.XFI = zona(32)
        self.CAR = zona(4)              # carriles de una celda de coeficientes
        self.PALE = zona(768)
        self.IFIN = c
        c += ANTES                      # ceros a la izquierda de la primera fila
        self.F0 = zona(MAX_FILA + ANTES)
        self.F1 = zona(MAX_FILA + ANTES)
        self.MUE = zona(MAX_FILA + 16)
        self.RS = zona(MAX_ANCHO)
        self.RN = zona(MAX_ANCHO)
        self.AC = zona(MAX_ANCHO)
        self.AN = zona(MAX_ANCHO)
        self.TRAB = zona(N_TRAB)
        self.HUF = self.TRAB            # 8 tablas de PASO_HUF
        self.PLA = self.HUF + 8 * PASO_HUF
        self.LINEA = self.TRAB + N_TRAB - MAX_FILA - 16
        assert c <= base + tam, 'poca arena'
        self.SEC, self.SECFIN = sec, sec + tam_sec
        self.ALM, self.ALMFIN = alm, alm + tam_alm
        self.COE, self.COEFIN = coe, coe + tam_coe - 2 * CACHE
        self.CAC = self.COEFIN

    # --- utilidades ---
    def _bucle(self, i, n, cuerpo, paso=1):
        """for i in range(0, n, paso)"""
        e = self.e
        e.pon(i, 0)
        e.mientras(getattr(e, i) < n, lambda: (
            cuerpo(), e.pon(i, getattr(e, i) + paso)))

    def _tabla(self, base, valores):
        for k, v in enumerate(valores):
            self.e.escribe(base + k, v)

    # --- arranque ---
    def empieza(self):
        """Antes de apuntar etapas"""
        e = self.e
        for n in ('IMNET', 'IMERR', 'IMPIDE', 'IMDIR', 'IMCT', 'IMNK', 'IMGEN', 'IMXR',
                  'IMPF'):
            e.pon(n, 0)

    def sin_etapas(self):
        """Para volver a apuntar, sin tocar lo demás de la imagen"""
        for n in ('IMNET', 'IMERR', 'IMDIR'):
            self.e.pon(n, 0)

    def apunta_etapa(self):
        """Guarda la etapa IMCODN con sus parámetros"""
        e = self.e

        def cabe():
            e.pon('IMQ', e.IMNET * 8 + self.ETA)
            for k, n in enumerate(('IMCODN', 'IMPREDN', 'IMCOLN', 'IMCLSN',
                                   'IMBPN', 'IMEARN')):
                e.escribe(e.IMQ + k, getattr(e, n))
            e.pon('IMNET', e.IMNET + 1)
        e.si(e.IMNET < MAX_ETAPAS, cabe, lambda: e.pon('IMERR', 1))

    def prepara(self):
        """Todas las etapas apuntadas: tablas fijas y primera etapa."""
        e = self.e
        base, larg = 3, []
        for i in range(28):
            x = 0 if i < 8 else (i - 4) // 4
            larg.append(base * 65536 + (1 << x))
            base += 1 << x
        larg += [258 * 65536 + 1, 0, 0, 0]
        base, dist = 1, []
        for i in range(30):
            x = 0 if i < 4 else (i - 2) // 2
            dist.append(base * 65536 + (1 << x))
            base += 1 << x
        self._tabla(self.LEXT, larg)
        self._tabla(self.DEXT, dist + [0, 0])
        self._tabla(self.CLO, _CL_ORDEN)
        self._tabla(self.POT, [1 << k for k in range(17)])
        self._tabla(self.CAR, [1 << 16 * k for k in range(4)])
        e.pon('IMET', 0)
        e.pon('IMSP', self.SEC)
        e.pon('IMYCC', 0)
        e.pon('IMYK', 0)
        self._coef_a_cero()
        for n in 'EWMFT':
            e.pon('IMG' + n, 0)
        e.si(e.IMGEN, lambda: self._bucle(
            'IMI', CACHE, lambda: e.escribe(e.IMI * 2 + self.CAC, 0)))
        for n in ('IMHAYM', 'IMHAY'):
            e.si(igual(e.IMPASO, 1 if n == 'IMHAYM' else 0),
                 lambda n=n: e.pon(n, 0))

        def de_fichero():
            e.pon('IMLP', self.FUE)
            e.pon('IMLFIN', self.FUE)
            e.pon('IMEOF', 0)
        e.si(e.IMDIR, lambda: e.pon('IMEOF', 1), de_fichero)
        # sin filtros: una etapa que copia
        def copia():
            for k, v in enumerate((0, 1, 1, 1, 8, 1)):
                e.escribe(self.ETA + k, v)
            e.pon('IMNET', 1)
        e.si(igual(e.IMNET, 0), copia)
        self._entra_etapa()

    def paleta(self):
        """La tabla de IMPAL, tal como está en el PDF, a tres celdas por color.

        Con IMPCR son octetos sueltos; si no, una cadena entre <> o ().  Deja
        IMPAL en la tabla nueva.
        """
        e = self.e
        e.pon('IMNC', 1)
        e.si(igual(e.IMPCN, 2), lambda: e.pon('IMNC', 3))
        e.si(igual(e.IMPCN, 3), lambda: e.pon('IMNC', 4))
        e.pon('IMN', (e.IMHIV + 1) * e.IMNC)        # octetos que faltan
        e.pon('IMJ', self.PALE)
        e.pon('IMK', 0)                             # componentes del color a medias
        e.pon('IMI', e.IMPAL)
        e.pon('IMA', e.lee(e.IMI))
        e.pon('IMFT', igual(e.IMA, 60))             # hexadecimal
        e.si(1 - e.IMPCR, lambda: e.pon('IMI', e.IMI + 1))
        self._bucle('IMU', 768, lambda: e.escribe(e.IMU + self.PALE, 0))

        def sale():
            """IMB es el octeto siguiente"""
            for k, d in enumerate(('IMCR', 'IMCG', 'IMCB', 'IMCK')):
                e.si(igual(e.IMK, k), lambda d=d: e.pon(d, e.IMB))
            e.pon('IMK', e.IMK + 1)
            e.pon('IMN', e.IMN - 1)

            def color():
                e.pon('IMK', 0)
                e.si(igual(e.IMNC, 1), lambda: (
                    e.pon('IMCG', e.IMCR), e.pon('IMCB', e.IMCR)))
                e.si(igual(e.IMNC, 4), lambda: tintas.color(
                    e, ('IMCR', 'IMCG', 'IMCB', 'IMCK'), ('IMCR', 'IMCG', 'IMCB'),
                    ['IMTP%d' % k for k in range(6)]))
                for c in ('IMCR', 'IMCG', 'IMCB'):
                    e.escribe(e.IMJ, getattr(e, c))
                    e.pon('IMJ', e.IMJ + 1)
            e.si(igual(e.IMK, e.IMNC), color)

        def hexa():
            def cifra():
                e.pon('IMB', e.IMACC * 16 + e.IMT)
                e.pon('IMBIT', 1 - e.IMBIT)
                e.pon('IMACC', e.IMT)
                e.si(1 - e.IMBIT, sale)
            e.pon('IMT', 99)
            e.si((ex(47) < e.IMA) * (e.IMA < 58), lambda: e.pon('IMT', e.IMA - 48))
            e.pon('IMU', e.IMA % 32)
            e.si((ex(64) < e.IMA) * (ex(0) < e.IMU) * (e.IMU < 7),
                 lambda: e.pon('IMT', e.IMU + 9))
            e.si(e.IMT < 16, cifra)
            e.si(igual(e.IMA, 62), lambda: e.pon('IMN', 0))

        def literal():
            e.pon('IMB', e.IMA)
            e.pon('IMT', 1)                         # da octeto

            def escape():
                e.pon('IMA', e.lee(e.IMI))
                e.pon('IMI', e.IMI + 1)
                e.pon('IMB', e.IMA)
                for a, v in zip(b'nrtbf', b'\n\r\t\b\f'):
                    e.si(igual(e.IMA, a), lambda v=v: e.pon('IMB', v))
                # barra y fin de línea: nada
                e.si(igual(e.IMA, 13), lambda: e.pon(
                    'IMI', e.IMI + igual(e.lee(e.IMI), 10)))
                e.si(igual(e.IMA, 10) + igual(e.IMA, 13), lambda: e.pon('IMT', 0))

                def octal():
                    e.pon('IMB', e.IMA - 48)
                    e.pon('IMU', 2)

                    def otra():
                        e.pon('IMU', e.IMU - 1)
                        e.pon('IMA', e.lee(e.IMI))
                        e.si((ex(47) < e.IMA) * (e.IMA < 56), lambda: (
                            e.pon('IMB', (e.IMB * 8 + e.IMA - 48) % 256),
                            e.pon('IMI', e.IMI + 1)), lambda: e.pon('IMU', 0))
                    e.mientras(e.IMU, otra)
                e.si((ex(47) < e.IMA) * (e.IMA < 56), octal)

            def cierra():
                e.si(e.IMBIT, lambda: e.pon('IMBIT', e.IMBIT - 1),
                     lambda: (e.pon('IMN', 0), e.pon('IMT', 0)))
            e.pon('IMU', e.IMA)
            e.si(igual(e.IMU, 40), lambda: e.pon('IMBIT', e.IMBIT + 1))
            e.si(igual(e.IMU, 41), cierra)
            e.si(igual(e.IMU, 92), escape)
            e.si(e.IMT, sale)

        def octeto():
            e.pon('IMA', e.lee(e.IMI))
            e.pon('IMI', e.IMI + 1)
            e.si(e.IMPCR, lambda: (e.pon('IMB', e.IMA), sale()), lambda: e.si(
                e.IMFT, hexa, literal))
            e.si(e.IMPAL + 4400 < e.IMI, lambda: e.pon('IMN', 0))
        e.pon('IMBIT', 0)                           # media cifra, o paréntesis
        e.pon('IMACC', 0)
        e.mientras(e.IMN, octeto)
        e.pon('IMPAL', self.PALE)

    def _entra_etapa(self):
        e = self.e
        e.pon('IMQ', e.IMET * 8 + self.ETA)
        for k, n in enumerate(('IMCOD', 'IMPRE', 'IMCOLN', 'IMCLSN', 'IMBPN',
                               'IMEAR')):
            e.pon(n, e.lee(e.IMQ + k))
        e.pon('IMULT', e.IMNET <= e.IMET + 1)
        for n in ('IMLISTO', 'IMFIN', 'IMFE', 'IMN', 'IMACC', 'IMBITS',
                  'IMPREV', 'IJSOF', 'IJSC', 'IJDRI', 'IJADO', 'IJLIN',
                  'IJLINS', 'IJPRO', 'IJCOE', 'IJEOB', 'IJV', 'IMRN', 'IMREPS', 'IMFILY'):
            e.pon(n, 0)
        e.pon('IMS', 1)
        e.pon('IJS', P48)
        e.pon('IMPW', 512)
        e.pon('IMNEXT', 258)
        e.pon('IMVP', self.TRAB)
        e.pon('IMRP', self.TRAB)
        e.pon('IMLN', self.TRAB)
        e.pon('IMFA', self.F0)
        e.pon('IMFB', self.F1)
        # el DCT solo vale como última etapa y no lleva predictor
        e.si(igual(e.IMCOD, 8), lambda: (
            e.pon('IMPRE', 1), e.si(1 - e.IMULT, lambda: e.pon('IMERR', 1))))
        e.si(1 - igual(e.IMCOD, 1) - igual(e.IMCOD, 5),
             lambda: e.pon('IMPRE', 1))

        def lzw():
            def una():
                e.escribe(e.IMI + self.LZW, e.IMI * (4096 + (1 << 20)) + (1 << 28))
            self._bucle('IMI', 256, una)
        e.si(igual(e.IMCOD, 5), lzw)

    # --- entrada ---
    def rellena(self):
        """Pasa a FUENTE la ventana (IMWPOS, IMWLEN), cuyos octetos llevan +1"""
        e = self.e
        # lo que quedaba va al principio
        def resto():
            e.pon('IMI', self.FUE)
            e.mientras(e.IMLP < e.IMLFIN, lambda: (
                e.escribe(e.IMI, e.lee(e.IMLP)),
                e.pon('IMI', e.IMI + 1), e.pon('IMLP', e.IMLP + 1)))
        resto()
        e.pon('IMLP', self.FUE)
        e.pon('IMLFIN', e.IMI)
        e.pon('IMT', e.IMFFIN - e.IMFPOS)
        e.si(e.IMT < e.IMWLEN, lambda: e.pon('IMWLEN', e.IMT))
        e.si(ex(VENTANA) < e.IMWLEN, lambda: e.pon('IMWLEN', VENTANA))
        e.pon('IMFPOS', e.IMFPOS + e.IMWLEN)
        e.si(e.IMWLEN, lambda: e.pon('IMEOF', e.IMFFIN <= e.IMFPOS),
             lambda: e.pon('IMEOF', 1))
        e.mientras(e.IMWLEN, lambda: (
            e.escribe(e.IMLFIN, e.lee(e.IMWPOS) - 1),
            e.pon('IMLFIN', e.IMLFIN + 1), e.pon('IMWPOS', e.IMWPOS + 1),
            e.pon('IMWLEN', e.IMWLEN - 1)))
        self._ceros_detras()

    def _ceros_detras(self):
        e = self.e
        for k in range(40):
            e.escribe(e.IMLFIN + k, 0)

    # --- bucle principal ---
    def corre(self):
        """Avanza hasta acabar o hasta que haga falta otra ventana (IMPIDE)"""
        e = self.e
        e.pon('IMPIDE', 0)
        e.pon('IMSI', 1)

        def tope():
            e.si(e.IMEOF, lambda: e.pon('IMTOPE', e.IMLFIN + 32),
                 lambda: e.si(e.IMLFIN < self.FUE + MARGEN + 1,
                              lambda: e.pon('IMTOPE', 0),
                              lambda: e.pon('IMTOPE', e.IMLFIN - MARGEN)))
        tope()
        e.si(e.IMGW, self._color_dado)

        # La vuelta decide un paso y lo da al mismo nivel, para no anidar.
        # 1..9 decodifica (código + 1), 10 fila, 11 fin, 12 línea de JPEG,
        # 13 el JPEG ya tiene todos los coeficientes, 14 colores por convertir
        def vuelta():
            # preparar la fila en cuanto se sepa qué viene
            e.si((1 - e.IMLISTO) * ((1 - igual(e.IMCOD, 8)) + e.IJSC),
                 self._prepara_filas)
            e.si(e.IMGT, self._tablas_color)
            e.pon('IMDAR', 0)
            e.si(e.IMERR, lambda: e.pon('IMSI', 0), lambda: e.si(
                e.IMGE, lambda: e.pon('IMDAR', 14), decide))
            for cod, f in ((1, self._flate), (8, self._jpeg), (5, self._lzw),
                           (3, self._a85), (2, self._hexa), (4, self._rl),
                           (0, self._crudo)):
                e.si(igual(e.IMDAR, cod + 1), f)
            e.si(igual(e.IMDAR, 10), self._fila)
            e.si(igual(e.IMDAR, 14), self._convierte)
            e.si(e.IMGF, self._acaba_fila)
            e.si(igual(e.IMDAR, 11), acaba)
            e.si(igual(e.IMDAR, 12), lambda: e.si(
                e.IJPL, self._linea_directa, self._linea_jpeg))
            e.si(igual(e.IMDAR, 13), self._empieza_salida)

        def decide():
            e.si(e.IMLISTO * (e.IMRP + e.IMROWL <= e.IMVP),
                 lambda: e.pon('IMDAR', 10), sin_fila)

        def sin_fila():
            e.si(e.IMFIN, lambda: e.si(
                igual(e.IJCOE, 1), lambda: e.pon('IMDAR', 13),
                lambda: e.pon('IMDAR', 11)), lambda: e.si(
                # líneas de JPEG pendientes: no hacen falta más datos
                e.IJLIN < e.IJLINS, lambda: e.pon('IMDAR', 12),
                lambda: e.si(e.IMLP < e.IMTOPE, lote, sin_datos)))

        def pide():
            e.pon('IMPIDE', 1)
            e.pon('IMSI', 0)
            # un salto que cayó más allá de lo cargado
            e.si(e.IMLFIN < e.IMLP, lambda: (
                e.pon('IMFPOS', e.IMFPOS + e.IMLP - e.IMLFIN),
                e.pon('IMLP', e.IMLFIN)))
            e.si(e.IMFFIN < e.IMFPOS, lambda: e.pon('IMFPOS', e.IMFFIN))

        def sin_datos():
            e.si(e.IMEOF, lambda: e.pon('IMFIN', 1), pide)

        def lote():
            self._desliza()
            e.pon('IMDAR', e.IMCOD + 1)

        def acaba():
            def suelta():
                self._suelta_grupo()

            def cola():
                # fila a medias: en una etapa intermedia va tal cual; en la
                # última se completa con ceros
                e.pon('IMU', e.IMVP - e.IMRP)

                def completa():
                    e.mientras(e.IMVP < e.IMRP + e.IMROWL, lambda: (
                        e.escribe(e.IMVP, 0), e.pon('IMVP', e.IMVP + 1)))
                    e.pon('IMLN', e.IMVP)
                e.si(e.IMULT * (1 - e.IMXR), completa,
                     lambda: e.pon('IMROWL', e.IMU))

            def fin():
                def otra():
                    e.pon('IMLP', self.SEC)
                    e.pon('IMLFIN', e.IMSP)
                    e.pon('IMEOF', 1)
                    self._ceros_detras()
                    # la entrada de la siguiente empieza donde empezó esta salida
                    e.pon('IMLP', e.IMCNT)
                    e.pon('IMSP', e.IMSP + 64)
                    e.pon('IMET', e.IMET + 1)
                    self._entra_etapa()
                    tope()
                    # CCITT, JBIG2 y JPX no van aquí: los recogen los suyos
                    e.si(igual(e.IMCOD, 7) + igual(e.IMCOD, 9)
                         + igual(e.IMCOD, 10),
                         lambda: e.pon('IMSI', 0))
                def ya():
                    # filas de un bloque a medias (datos cortados)
                    e.si(e.IMWD, self._fila_hecha)
                    e.si(e.IMRN, self._saca_fila)
                    e.si(1 - e.IMXR, self._cierra)
                    e.pon('IMSI', 0)
                e.si(e.IMULT, ya, otra)
            e.si(e.IMN * (igual(e.IMCOD, 3) + igual(e.IMCOD, 2)), suelta,
                 lambda: e.si(e.IMLISTO * (e.IMRP < e.IMVP), cola, fin))
        e.mientras(e.IMSI, vuelta)

    def _desliza(self):
        """Hace sitio en la ventana de salida conservando 32 KB de historia
        y la fila anterior"""
        e = self.e

        def mueve():
            e.pon('IMI', e.IMRP - e.IMROWL)
            e.si(e.IMVP < e.IMI + 32768, lambda: e.pon('IMI', e.IMVP - 32768))
            e.pon('IMT', e.IMI - self.TRAB)
            e.pon('IMJ', self.TRAB)
            e.mientras(e.IMI < e.IMVP, lambda: (
                e.escribe(e.IMJ, e.lee(e.IMI)),
                e.pon('IMI', e.IMI + 1), e.pon('IMJ', e.IMJ + 1)))
            e.pon('IMVP', e.IMVP - e.IMT)
            e.pon('IMRP', e.IMRP - e.IMT)
            e.si(e.IMLN < e.IMT + self.TRAB,
                 lambda: e.pon('IMLN', self.TRAB),
                 lambda: e.pon('IMLN', e.IMLN - e.IMT))
        e.si((1 - igual(e.IMCOD, 8))
             * (ex(self.TRAB + N_TRAB - MAX_FILA - 80_000) < e.IMVP), mueve)
        e.pon('IMVT', e.IMRP + e.IMROWL)

    def _sale(self, v):
        e = self.e
        e.escribe(e.IMVP, v)
        e.pon('IMVP', e.IMVP + 1)

    # --- decodificadores: avanzan un lote ---
    def _mientras_quepa(self, cuerpo, extra=None):
        e = self.e
        c = (e.IMLP < e.IMTOPE) * (e.IMVP < e.IMVT)
        e.mientras(c if extra is None else c * extra, cuerpo)

    def _crudo(self):
        e = self.e

        def uno():
            e.escribe(e.IMVP, e.lee(e.IMLP))
            e.pon('IMVP', e.IMVP + 1)
            e.pon('IMLP', e.IMLP + 1)
        e.mientras((e.IMLP < e.IMTOPE) * (e.IMLP < e.IMLFIN)
                   * (e.IMVP < e.IMVT), uno)
        e.pon('IMLN', e.IMVP)
        e.si(e.IMEOF * (e.IMLFIN <= e.IMLP), lambda: e.pon('IMFIN', 1))

    def _rl(self):
        e = self.e

        def uno():
            e.pon('IMC', e.lee(e.IMLP))
            e.pon('IMLP', e.IMLP + 1)

            def literal():
                e.pon('IMC', e.IMC + 1)
                e.mientras(e.IMC, lambda: (
                    self._sale(e.lee(e.IMLP)), e.pon('IMLP', e.IMLP + 1),
                    e.pon('IMC', e.IMC - 1)))

            def repite():
                e.pon('IMC', 257 - e.IMC)
                e.pon('IMT', e.lee(e.IMLP))
                e.pon('IMLP', e.IMLP + 1)
                e.mientras(e.IMC, lambda: (
                    self._sale(e.IMT), e.pon('IMC', e.IMC - 1)))
            e.si(e.IMC < 128, literal, lambda: e.si(
                igual(e.IMC, 128), lambda: (
                    e.pon('IMFIN', 1), e.pon('IMTOPE', 0)), repite))
            e.si(e.IMEOF * (e.IMLFIN <= e.IMLP), lambda: (
                e.pon('IMFIN', 1), e.pon('IMTOPE', 0)))
        self._mientras_quepa(uno)
        e.pon('IMLN', e.IMVP)

    def _a85(self):
        e = self.e

        def uno():
            e.pon('IMC', e.lee(e.IMLP))
            e.pon('IMLP', e.IMLP + 1)

            def cifra():
                e.pon('IMACC', e.IMACC * 85 + e.IMC - 33)
                e.pon('IMN', e.IMN + 1)

                def cinco():
                    for d in (1 << 24, 1 << 16, 256, 1):
                        self._sale(e.IMACC // d % 256)
                    e.pon('IMN', 0)
                    e.pon('IMACC', 0)
                e.si(igual(e.IMN, 5), cinco)

            def otra():
                e.si(igual(e.IMC, 122) * igual(e.IMN, 0), lambda: [
                    self._sale(0) for _ in range(4)] and None)
                e.si(igual(e.IMC, 126), lambda: (
                    e.pon('IMFIN', 1), e.pon('IMTOPE', 0)))
            e.si((ex(32) < e.IMC) * (e.IMC < 118), cifra, otra)
        self._mientras_quepa(uno)
        e.pon('IMLN', e.IMVP)

    def _hexa(self):
        e = self.e

        def uno():
            e.pon('IMC', e.lee(e.IMLP))
            e.pon('IMLP', e.IMLP + 1)
            e.pon('IMT', 16)
            e.si((ex(47) < e.IMC) * (e.IMC < 58),
                 lambda: e.pon('IMT', e.IMC - 48))
            for a in (65, 97):
                e.si((ex(a - 1) < e.IMC) * (e.IMC < a + 6),
                     lambda a=a: e.pon('IMT', e.IMC - (a - 10)))

            def cifra():
                def dos():
                    self._sale(e.IMACC * 16 + e.IMT)
                    e.pon('IMN', 0)
                e.si(e.IMN, dos, lambda: (
                    e.pon('IMACC', e.IMT), e.pon('IMN', 1)))
            e.si(e.IMT < 16, cifra)
            e.si(igual(e.IMC, 62), lambda: (
                e.pon('IMFIN', 1), e.pon('IMTOPE', 0)))
        self._mientras_quepa(uno)
        e.pon('IMLN', e.IMVP)

    def _suelta_grupo(self):
        """Grupo a medias al final de ASCII85 o ASCIIHex"""
        e = self.e

        def a85():
            e.pon('IMU', e.IMN)
            e.mientras(e.IMN < 5, lambda: (
                e.pon('IMACC', e.IMACC * 85 + 84), e.pon('IMN', e.IMN + 1)))
            for k, d in enumerate((1 << 24, 1 << 16, 256)):
                e.si(ex(k + 1) < e.IMU,
                     lambda d=d: self._sale(e.IMACC // d % 256))
        e.si(igual(e.IMCOD, 3), a85, lambda: self._sale(e.IMACC * 16))
        e.pon('IMLN', e.IMVP)
        e.pon('IMN', 0)

    # --- LZW ---
    def _lzw(self):
        """código = prefijo + 4096 carácter + 2^20 primero + 2^28 longitud"""
        e = self.e

        def fin():
            e.pon('IMFIN', 1)
            e.pon('IMTOPE', 0)

        def uno():
            e.mientras(ex(255) < e.IJS, lambda: (
                e.pon('IJS', e.IJS // 256),
                e.pon('IJV', e.lee(e.IMLP) * e.IJS + e.IJV),
                e.pon('IMLP', e.IMLP + 1)))
            e.pon('IMT', e.IJV * e.IMPW)
            e.pon('IMC', e.IMT // P48)
            e.pon('IJV', e.IMT % P48)
            e.pon('IJS', e.IJS * e.IMPW)

            def limpia():
                e.pon('IMNEXT', 258)
                e.pon('IMPW', 512)
                e.pon('IMPREV', 0)

            def cadena():
                def anade():
                    e.pon('IMP', e.lee(e.IMPREV - 1 + self.LZW))
                    e.si(e.IMC < e.IMNEXT,
                         lambda: e.pon('IMT', e.lee(e.IMC + self.LZW)),
                         lambda: e.pon('IMT', e.IMP))
                    e.escribe(e.IMNEXT + self.LZW,
                              (e.IMP // (1 << 28) + 1) * (1 << 28)
                              + e.IMP // (1 << 20) % 256 * (1 << 20)
                              + e.IMT // (1 << 20) % 256 * 4096
                              + e.IMPREV - 1)
                    e.pon('IMNEXT', e.IMNEXT + 1)
                e.si((0 < e.IMPREV) * (e.IMNEXT < 4096), anade)

                def saca():
                    e.pon('IMPREV', e.IMC + 1)
                    e.pon('IMP', e.lee(e.IMC + self.LZW))
                    e.pon('IMLEN', e.IMP // (1 << 28))
                    e.pon('IMVP', e.IMVP + e.IMLEN)
                    e.pon('IMQ', e.IMVP)

                    def letra():
                        e.pon('IMQ', e.IMQ - 1)
                        e.escribe(e.IMQ, e.IMP // 4096 % 256)
                        e.pon('IMLEN', e.IMLEN - 1)
                        e.si(e.IMLEN, lambda: e.pon(
                            'IMP', e.lee(e.IMP % 4096 + self.LZW)))
                    e.mientras(e.IMLEN, letra)
                e.si(e.IMC < e.IMNEXT, saca, fin)
                e.si((e.IMPW <= e.IMNEXT + e.IMEAR) * (e.IMPW < 4096),
                     lambda: e.pon('IMPW', e.IMPW * 2))
            e.si(igual(e.IMC, 256), limpia, lambda: e.si(
                igual(e.IMC, 257), fin, cadena))
        self._mientras_quepa(uno)
        e.pon('IMLN', e.IMVP)

    # --- Flate ---
    def _llena(self):
        """Al menos 48 bits en IMBITS; IMS = 2^bits"""
        e = self.e
        e.mientras(e.IMS < P48, lambda: (
            e.pon('IMBITS', e.lee(e.IMLP) * e.IMS + e.IMBITS),
            e.pon('IMS', e.IMS * 256),
            e.pon('IMLP', e.IMLP + 1)))

    def _bits(self, d, n):
        e = self.e
        e.pon(d, e.IMBITS % (1 << n))
        e.pon('IMBITS', e.IMBITS // (1 << n))
        e.pon('IMS', e.IMS // (1 << n))

    def _huffman(self, larg, n, tabla, masc):
        """tabla[bits] = símbolo * 65536 + 2^largo a partir de los largos"""
        e = self.e
        e.pon('IMMAX', 0)
        self._bucle('IMI', n, lambda: (
            e.pon('IMT', e.lee(e.IMI + larg)),
            e.si(e.IMMAX < e.IMT, lambda: e.pon('IMMAX', e.IMT))))
        e.pon(masc, e.lee(e.IMMAX + self.POT))
        mm = getattr(e, masc)
        self._bucle('IMI', mm, lambda: e.escribe(e.IMI + tabla, 0))
        e.pon('IMR', 0)         # código, con los bits del revés
        e.pon('IMK', 1)         # largo
        e.pon('IMP', 2)         # 2^largo

        def largo():
            def simbolo():
                def suyo():
                    e.pon('IMJ', e.IMR)
                    e.pon('IMT', e.IMI * 65536 + e.IMP)
                    e.mientras(e.IMJ < mm, lambda: (
                        e.escribe(e.IMJ + tabla, e.IMT),
                        e.pon('IMJ', e.IMJ + e.IMP)))
                    # siguiente código: suma uno por el bit de más peso
                    e.pon('IMBIT', e.IMP // 2)
                    e.mientras(e.IMBIT * (e.IMR // (e.IMBIT + (1 - (0 < e.IMBIT)))
                                          % 2), lambda: (
                        e.pon('IMR', e.IMR - e.IMBIT),
                        e.pon('IMBIT', e.IMBIT // 2)))
                    e.pon('IMR', e.IMR + e.IMBIT)
                e.si(igual(e.lee(e.IMI + larg), e.IMK), suyo)
            self._bucle('IMI', n, simbolo)
            e.pon('IMK', e.IMK + 1)
            e.pon('IMP', e.IMP * 2)
        e.mientras(e.IMK <= e.IMMAX, largo)

    def _codigo(self, d, tabla, masc):
        """d = símbolo; IMP = 0 si el código no existe"""
        e = self.e
        e.pon('IMT', e.lee(e.IMBITS % getattr(e, masc) + tabla))
        e.pon('IMP', e.IMT % 65536)
        e.pon(d, e.IMT // 65536)

        def gasta():
            e.pon('IMBITS', e.IMBITS // e.IMP)
            e.pon('IMS', e.IMS // e.IMP)
        e.si(e.IMP, gasta, lambda: (e.pon('IMFIN', 1), e.pon('IMFE', 4)))

    def _llena4(self):
        """Al menos 31 bits en IMBITS, de cuatro octetos en cuatro"""
        e = self.e

        # sin saltos: cuando toca es imprevisible
        e.pon('IMC', e.IMS < 1 << 31)
        v = e.lee(e.IMLP + 3)
        for k in (2, 1, 0):
            v = v * 256 + e.lee(e.IMLP + k)
        e.pon('IMBITS', v * e.IMC * e.IMS + e.IMBITS)
        e.pon('IMS', (e.IMC * (P32 - 1) + 1) * e.IMS)
        e.pon('IMLP', e.IMC * 4 + e.IMLP)

    def _dos_niveles(self, larg, n, tabla, valor):
        """Tabla de N1 entradas y, para los códigos más largos, otras de N2.

        Entrada: 2^largo + 2^16 · 2^(largo + bits extra) + 2^48 · valor, o
        2^16 · la tabla donde seguir.  `valor` deja en IMT 2^16 · valor +
        2^(bits extra) del símbolo IMI.
        """
        e = self.e
        e.pon('IMMAX', 0)
        self._bucle('IMI', n, lambda: (
            e.pon('IMT', e.lee(e.IMI + larg)),
            e.si(e.IMMAX < e.IMT, lambda: e.pon('IMMAX', e.IMT))))
        self._bucle('IMI', ex(N1), lambda: e.escribe(e.IMI + tabla, 0))
        e.pon('IMSUB', tabla + N1)
        e.pon('IMR', 0)         # código, con los bits del revés
        e.pon('IMK', 1)         # largo
        e.pon('IMP', 2)         # 2^largo

        def corto():
            e.pon('IMJ', e.IMR)
            e.mientras(e.IMJ < N1, lambda: (
                e.escribe(e.IMJ + tabla, e.IMT),
                e.pon('IMJ', e.IMJ + e.IMP)))

        def largo():
            e.pon('IMQ', e.IMR % N1 + tabla)
            e.pon('IMU', e.lee(e.IMQ))

            def nueva():
                e.pon('IMU', e.IMSUB * 65536)
                e.escribe(e.IMQ, e.IMU)
                for k in range(N2):
                    e.escribe(e.IMSUB + k, 0)
                e.pon('IMSUB', e.IMSUB + N2)
            e.si(1 - (0 < e.IMU), nueva)

            def llena():
                e.pon('IMU', e.IMU // 65536)
                e.pon('IMJ', e.IMR // N1)
                e.mientras(e.IMJ < N2, lambda: (
                    e.escribe(e.IMJ + e.IMU, e.IMT),
                    e.pon('IMJ', e.IMJ + e.IMP // N1)))
            # si no, sobran códigos: el fichero está mal
            e.si(1 - (0 < e.IMU % 65536), llena)

        def de_largo():
            def suyo():
                valor()
                e.pon('IMU', e.IMT % 65536)
                e.pon('IMU', e.IMU + igual(e.IMU, 0))
                e.pon('IMT', (e.IMT // 65536 * P32 + e.IMU * e.IMP) * 65536
                      + e.IMP)
                e.si(e.IMP <= N1, corto, largo)
                # siguiente código: suma uno por el bit de más peso
                e.pon('IMBIT', e.IMP // 2)
                e.mientras(e.IMBIT * (e.IMR // (e.IMBIT + (1 - (0 < e.IMBIT)))
                                      % 2), lambda: (
                    e.pon('IMR', e.IMR - e.IMBIT),
                    e.pon('IMBIT', e.IMBIT // 2)))
                e.pon('IMR', e.IMR + e.IMBIT)
            self._bucle('IMI', n, lambda: e.si(
                igual(e.lee(e.IMI + larg), e.IMK), suyo))
            e.pon('IMK', e.IMK + 1)
            e.pon('IMP', e.IMP * 2)
        e.mientras(e.IMK <= e.IMMAX, de_largo)

    def _valor(self, d, tabla, malo):
        """d = valor del código que viene más sus bits extra; `malo` si no existe"""
        e = self.e
        e.pon('IMT', e.lee(e.IMBITS % N1 + tabla))
        e.pon('IMP', e.IMT % 65536)

        def raro():
            e.si(e.IMT, lambda: e.pon(
                'IMT', e.lee(e.IMBITS // N1 % N2 + e.IMT // 65536)))
            e.si(1 - (0 < e.IMT), lambda: e.pon('IMT', malo * P48 + 65537))
            e.pon('IMP', e.IMT % 65536)
        e.si(1 - (0 < e.IMP), raro)
        e.pon('IMPT', e.IMT // 65536 % P32)
        e.pon(d, e.IMT // P48 + e.IMBITS % e.IMPT // e.IMP)
        e.pon('IMBITS', e.IMBITS // e.IMPT)
        e.pon('IMS', e.IMS // e.IMPT)

    def _flate(self):
        """IMFE: 0 cabecera zlib, 1 bloque nuevo, 2 comprimido, 3 sin comprimir,
        4 error; 5 a 8 la cabecera de cada clase de bloque y 9 sus tablas"""
        e = self.e

        def zlib():
            e.pon('IMA', e.lee(e.IMLP))
            e.pon('IMB', e.lee(e.IMLP + 1))
            e.si(igual(e.IMA % 16, 8) * igual((e.IMA * 256 + e.IMB) % 31, 0),
                 lambda: e.pon('IMLP', e.IMLP + 2))
            e.pon('IMFE', 1)
            e.pon('IMBF', 0)

        def bloque():
            self._llena()
            self._bits('IMBF', 1)
            self._bits('IMA', 2)

            # cada clase sigue en su propio paso
            e.pon('IMFE', e.IMA + 5)

        def guardado():
            # hasta el siguiente octeto: 256^k da resto 1 entre 255
            e.mientras(ex(1) < e.IMS % 255, lambda: self._bits('IMT', 1))
            self._bits('IMLEN', 16)
            self._bits('IMT', 16)
            e.mientras(ex(1) < e.IMS, lambda: (
                e.pon('IMLP', e.IMLP - 1), e.pon('IMS', e.IMS // 256)))
            e.pon('IMBITS', 0)
            e.pon('IMFE', 3)

        def fijo():
            for a, z, v in ((0, 144, 8), (144, 256, 9), (256, 280, 7),
                            (280, 288, 8), (288, 320, 5)):
                e.pon('IMI', a)
                e.mientras(e.IMI < z, lambda v=v: (
                    e.escribe(e.IMI + self.LARG, v),
                    e.pon('IMI', e.IMI + 1)))
            e.pon('IMHL', 288)
            e.pon('IMFE', 9)

        def dinamico():
            self._bits('IMHL', 5)
            self._bits('IMHD', 5)
            self._bits('IMB', 4)
            e.pon('IMHL', e.IMHL + 257)
            e.pon('IMHD', e.IMHD + 1)
            e.pon('IMB', e.IMB + 4)
            self._bucle('IMI', 19, lambda: e.escribe(e.IMI + self.LARG, 0))

            def uno():
                self._llena()
                self._bits('IMT', 3)
                e.escribe(e.lee(e.IMI + self.CLO) + self.LARG, e.IMT)
            self._bucle('IMI', e.IMB, uno)
            self._huffman(self.LARG, 19, self.LIT, 'IMML')
            e.pon('IMI', 0)
            e.pon('IMLN0', 0)

            def largo():
                self._llena()
                self._codigo('IMSYM', self.LIT, 'IMML')

                def pon():
                    e.escribe(e.IMI + self.LARG, e.IMSYM)
                    e.pon('IMLN0', e.IMSYM)
                    e.pon('IMI', e.IMI + 1)

                def rep():
                    def r16():
                        self._bits('IMT', 2)
                        e.pon('IMT', e.IMT + 3)

                    def r17():
                        self._bits('IMT', 3)
                        e.pon('IMT', e.IMT + 3)
                        e.pon('IMLN0', 0)

                    def r18():
                        self._bits('IMT', 7)
                        e.pon('IMT', e.IMT + 11)
                        e.pon('IMLN0', 0)
                    e.si(igual(e.IMSYM, 16), r16, lambda: e.si(
                        igual(e.IMSYM, 17), r17, r18))
                    e.mientras(e.IMT, lambda: (
                        e.escribe(e.IMI + self.LARG, e.IMLN0),
                        e.pon('IMI', e.IMI + 1), e.pon('IMT', e.IMT - 1)))
                e.si(e.IMP, lambda: e.si(e.IMSYM < 16, pon, rep),
                     lambda: e.pon('IMI', 400))
            e.mientras(e.IMI < e.IMHL + e.IMHD, largo)
            # los de distancia, a su sitio fijo
            e.pon('IMI', 32)

            def baja():
                e.pon('IMI', e.IMI - 1)
                e.si(e.IMI < e.IMHD, lambda: e.pon(
                    'IMT', e.lee(e.IMHL + e.IMI + self.LARG)),
                    lambda: e.pon('IMT', 0))
                e.escribe(e.IMI + (self.LARG + 288), e.IMT)
            e.mientras(e.IMI, baja)
            e.si(1 - e.IMFIN, lambda: e.pon('IMFE', 9))

        def tablas():
            # literales, 256 el fin y desde 512 los largos de copia
            self._dos_niveles(self.LARG, e.IMHL, self.LIT, lambda: e.si(
                e.IMI < 257, lambda: e.pon('IMT', e.IMI * 65536 + 1),
                lambda: e.pon('IMT', e.lee(e.IMI + (self.LEXT - 257))
                              + 512 * 65536)))
            self._dos_niveles(self.LARG + 288, 32, self.DST, lambda: e.pon(
                'IMT', e.lee(e.IMI + self.DEXT)))
            e.pon('IMFE', 2)

        def guardados():
            e.mientras((e.IMLP < e.IMTOPE) * (e.IMVP < e.IMVT) * (0 < e.IMLEN),
                       lambda: (self._sale(e.lee(e.IMLP)),
                                e.pon('IMLP', e.IMLP + 1),
                                e.pon('IMLEN', e.IMLEN - 1)))
            e.pon('IMLN', e.IMVP)
            e.si(1 - (0 < e.IMLEN), acaba_bloque)

        def acaba_bloque():
            e.pon('IMFE', 1)
            e.si(e.IMBF, lambda: e.pon('IMFIN', 1))

        def simbolo():
            self._llena4()
            self._valor('IMSYM', self.LIT, 257)

            def literal():
                e.escribe(e.IMVP, e.IMSYM)
                e.pon('IMVP', e.IMVP + 1)
                e.pon('IMLN', e.IMVP)

            def mal():
                e.pon('IMFIN', 1)
                e.pon('IMFE', 4)

            def copia():
                self._llena4()
                self._valor('IMDIST', self.DST, 0)
                e.si(e.IMDIST * (e.IMDIST + self.TRAB <= e.IMVP), traslada, mal)

            def traslada():
                e.pon('IMQ', e.IMVP - e.IMDIST)
                e.pon('IMLEN', e.IMSYM - 512)

                # de ocho en ocho: lo que sobre lo pisa lo siguiente
                def ocho():
                    for k in range(8):
                        e.escribe(e.IMVP + k, e.lee(e.IMQ + k))
                ocho()
                e.mientras(ex(8) < e.IMLEN, lambda: (
                    e.pon('IMVP', e.IMVP + 8), e.pon('IMQ', e.IMQ + 8),
                    e.pon('IMLEN', e.IMLEN - 8), ocho()))
                e.pon('IMVP', e.IMVP + e.IMLEN)
                e.si(1 - igual(e.IMDIST, e.IMROWL),
                     lambda: e.pon('IMLN', e.IMVP))
            e.si(e.IMSYM < 256, literal, lambda: e.si(
                ex(514) < e.IMSYM, copia, lambda: e.si(
                    igual(e.IMSYM, 256), acaba_bloque, mal)))
        e.si(igual(e.IMFE, 0), zlib)
        e.si(igual(e.IMFE, 1), bloque)
        e.si(igual(e.IMFE, 5), guardado)
        e.si(igual(e.IMFE, 6), fijo)
        e.si(igual(e.IMFE, 7), dinamico)
        e.si(igual(e.IMFE, 8), lambda: e.pon('IMFIN', 1))
        e.si(igual(e.IMFE, 9), tablas)
        e.si(igual(e.IMFE, 2), lambda: self._mientras_quepa(
            simbolo, igual(e.IMFE, 2)))
        e.si(igual(e.IMFE, 3), guardados)

    # --- filas ---
    def _prepara_filas(self):
        """Largo de fila, predictor, factores de reducción y tablas de color"""
        e = self.e
        e.pon('IMLISTO', 1)
        e.pon('IJPL', 0)

        def intermedia():
            e.pon('IMCNT', e.IMSP)
            e.si(ex(1) < e.IMPRE, con_pred, lambda: e.pon('IMROWL', 1024))

        def con_pred():
            e.pon('IMT', e.IMCLSN * e.IMBPN)
            e.pon('IMBPP', (e.IMT + 7) // 8)
            e.pon('IMROWL', (e.IMCOLN * e.IMT + 7) // 8)
            e.si(ex(9) < e.IMPRE, lambda: e.pon('IMROWL', e.IMROWL + 1))
            e.si((ex(ANTES) < e.IMBPP) + igual(e.IMBPP, 0)
                 + igual(e.IMBPN, 0),
                 lambda: e.pon('IMERR', 1))
            e.si(ex(MAX_FILA) < e.IMROWL, lambda: e.pon('IMERR', 1))

            def limpia(f):
                return lambda: self._bucle(
                    'IMI', e.IMROWL + ANTES,
                    lambda: e.escribe(e.IMI + (f - ANTES), 0))
            for f in (self.F0, self.F1):
                e.si(1 - e.IMERR, limpia(f))

        def ultima():
            self._factores()
            e.pon('IMU', (e.IMW * e.IMNC * e.IMBPC + 7) // 8)
            e.si(igual(e.IMCOD, 8), lambda: e.pon('IMU', e.IMW * e.IMNC))
            e.pon('IMROWL', e.IMU)
            # no cabe entera: a trozos, que no pueden llevar predictor
            e.pon('IMSG', (1 - igual(e.IMCOD, 8)) * (0 < (
                (ex(MAX_FILA) < e.IMU)
                + (e.IMBPC < 8) * (ex(MAX_FILA) < e.IMW * e.IMNC))))

            def pred():
                con_pred()
                e.pon('IMT', e.IMROWL - (ex(9) < e.IMPRE))

                def aparte():
                    # sus filas no son las de la imagen: una etapa más
                    e.pon('IMQ', e.IMNET * 8 + self.ETA)
                    for k, v in enumerate((0, 1, 1, 1, 8, 1)):
                        e.escribe(e.IMQ + k, v)
                    e.pon('IMNET', e.IMNET + 1)
                    e.pon('IMULT', 0)
                    e.pon('IMCNT', e.IMSP)
                    e.pon('IMSG', 0)
                e.si(1 - igual(e.IMT, e.IMU) * (1 - e.IMSG), aparte)
            e.si(ex(1) < e.IMPRE, pred)

            def a_trozos():
                # columnas enteras del almacén y octetos enteros
                e.pon('IMT', e.IMFX * 8)
                e.pon('IMU', e.IMT * e.IMNC * (igual(e.IMBPC, 16) + 1))
                e.pon('IMSG', ex(MAX_FILA) // e.IMU * e.IMT)
                e.si(e.IMSG, self._trozo_de_fila, lambda: e.pon('IMERR', 1))
            e.si(e.IMSG, a_trozos)
            # la tabla de un color general de una componente, antes
            e.si(e.IMGEN * igual(e.IMNC, 1), lambda: (
                e.pon('IMGE', 2), e.pon('IMGI', 0),
                e.pon('IMPAL', self.PALE), e.pon('IMHIV', 255)),
                lambda: e.pon('IMGT', 1))
        # dimensiones absurdas: no se multiplica con ellas
        e.si((ex(MAX_LADO) < e.IMCOLN) + (ex(64) < e.IMCLSN)
             + (ex(16) < e.IMBPN), lambda: e.pon('IMERR', 1))
        e.si(1 - e.IMERR, lambda: e.si(
            e.IMULT * (1 - e.IMXR), ultima, intermedia))
        e.si(ex(MAX_FILA) < e.IMROWL, lambda: e.pon('IMERR', 1))
        e.si(igual(e.IMROWL, 0), lambda: e.pon('IMERR', 1))
        e.pon('IMVT', e.IMRP + e.IMROWL)

    def _trozo_de_fila(self):
        """Lo que mide el trozo que empieza en el píxel IMWD"""
        e = self.e
        e.pon('IMWS', e.IMW - e.IMWD)
        e.si(e.IMSG < e.IMWS, lambda: e.pon('IMWS', e.IMSG))
        e.pon('IMROWL', (e.IMWS * e.IMNC * e.IMBPC + 7) // 8)

    def _factores(self):
        """FX, FY, DW, DH y el sitio del almacén"""
        e = self.e
        e.pon('IMWD', 0)
        e.pon('IMWS', e.IMW)
        e.si(igual(e.IMW, 0) + igual(e.IMH, 0) + (ex(MAX_LADO) < e.IMW)
             + (ex(MAX_LADO) < e.IMH),
             lambda: e.pon('IMERR', 1))
        for f, w, p in (('IMFX', 'IMW', 'IMPXU'), ('IMFY', 'IMH', 'IMPXV')):
            e.pon(f, getattr(e, w) // getattr(e, p))
            # si se reduce mucho, dos grupos por píxel: con uno, que casi nunca
            # cae justo, la imagen baila medio píxel
            e.si(ex(3) < getattr(e, f), lambda f=f, w=w, p=p: e.pon(
                f, getattr(e, w) // (getattr(e, p) * 2)))
            e.si(igual(getattr(e, f), 0), lambda f=f: e.pon(f, 1))
            e.si(ex(90) < getattr(e, f), lambda f=f: e.pon(f, 90))
        e.si(e.IMFX * MAX_ANCHO < e.IMW, lambda: e.pon(
            'IMFX', (e.IMW + (MAX_ANCHO - 1)) // MAX_ANCHO))
        # lados en 1/256 de muestra; si se saca a menor escala ya los dejó la cabecera
        e.si(e.IJSOF * (e.IJB8 < 8), lambda: None, lambda: (
            e.pon('IMEXU', e.IMW * 256), e.pon('IMEXV', e.IMH * 256)))
        # la máscara va primero y deja sitio a la imagen
        e.pon('IMALM', self.ALM)
        e.pon('IMU', (self.ALMFIN - self.ALM) * 9 // 20)

        def imagen():
            e.si(e.IMHAYM, lambda: e.pon('IMALM', e.IMMB + e.IMMW * e.IMMH))
            e.pon('IMU', self.ALMFIN - e.IMALM)
        e.si(1 - e.IMPASO, imagen)
        e.pon('IMSM', 1)

        def prueba():
            e.pon('IMDW', (e.IMW + e.IMFX - 1) // e.IMFX)
            e.pon('IMDH', (e.IMH + e.IMFY - 1) // e.IMFY)
            e.pon('IMSM', (e.IMU < e.IMDW * e.IMDH) + (ex(MAX_ANCHO) < e.IMDW))

            def sube():
                # el eje que menos se reduce, primero
                e.si(e.IMFY < e.IMFX, lambda: e.pon('IMFY', e.IMFY + 1),
                     lambda: e.pon('IMFX', e.IMFX + 1))
            e.si(e.IMSM, sube)
        e.si(e.IMERR, lambda: e.pon('IMSM', 0))
        e.mientras(e.IMSM, prueba)
        e.si(ex(8192) < e.IMFX * e.IMFY, lambda: e.pon('IMERR', 1))

        def limpia():
            self._bucle('IMI', e.IMDW * e.IMDH,
                        lambda: e.escribe(e.IMALM + e.IMI, 0))
            self._bucle('IMI', e.IMDW, lambda: (
                e.escribe(e.IMI + self.AC, 0), e.escribe(e.IMI + self.AN, 0),
                e.escribe(e.IMI + self.RS, 0), e.escribe(e.IMI + self.RN, 0)))
            e.pon('IMOP', e.IMALM)
        e.si(1 - e.IMERR, limpia)

    def _decode(self, k, v, tope, escala):
        """IMDX = la muestra `v`, de 0 a `tope`, pasada por el par `k` de
        /Decode, en 1/`escala`; como poco 0"""
        e = self.e
        e.pon('IMDY', 0)
        for n, peso in (('IMDA%d' % k, tope - v), ('IMDB%d' % k, v)):
            x = getattr(e, n)
            e.pon('IMDX', x // 2)
            e.si(ex(DEC_CERO) < e.IMDX, lambda: e.pon('IMDX', DEC_CERO))
            e.si(x % 2, lambda: e.pon('IMDX', DEC_CERO - e.IMDX),
                 lambda: e.pon('IMDX', DEC_CERO + e.IMDX))
            e.pon('IMDY', e.IMDX * peso + e.IMDY)
        e.pon('IMDX', 0)
        e.si(ex(DEC_CERO) * tope < e.IMDY, lambda: e.pon(
            'IMDX', ((e.IMDY - ex(DEC_CERO) * tope) * escala
                     + ex(DEC_UNO // 2) * tope) // (ex(DEC_UNO) * tope)))

    def _tablas_color(self):
        e = self.e
        e.pon('IMGT', 0)
        e.pon('IMMXV', 255)
        e.si(e.IMBPC < 8, lambda: e.pon(
            'IMMXV', e.lee(e.IMBPC + self.POT) - 1))

        def valor():
            e.pon('IMI', 0)

            def uno():
                e.pon('IMT', e.IMI)
                e.si(e.IMMXV < e.IMT, lambda: e.pon('IMT', e.IMMXV))
                e.pon('IMU', e.IMT)      # sin invertir

                def mascara():
                    e.pon('IMT', igual(e.IMU, e.IMV0) * 255)

                def paleta():
                    e.si(e.IMDEN, lambda: (
                        self._decode(0, e.IMU, e.IMMXV, 1),
                        e.pon('IMT', e.IMDX)))
                    e.si(e.IMHIV < e.IMT, lambda: e.pon('IMT', e.IMHIV))
                    e.pon('IMQ', e.IMT * 3 + e.IMPAL)
                    e.pon('IMT', e.lee(e.IMQ + 2) * S2
                          + e.lee(e.IMQ + 1) * S1 + e.lee(e.IMQ))

                def gris():
                    e.pon('IMT', (e.IMT * 255 + e.IMMXV // 2) // e.IMMXV)
                    e.si(e.IMDEN, lambda: (
                        self._decode(0, e.IMU, e.IMMXV, 255),
                        e.si(ex(255) < e.IMDX, lambda: e.pon('IMDX', 255)),
                        e.pon('IMT', e.IMDX)))
                    e.si(e.IMDSE, lambda: e.pon('IMT', 255 - e.IMT))
                    e.pon('IMT', e.IMT * (1 + S1 + S2))

                def varios():
                    e.pon('IMQ', e.IMU)
                    e.pon('IMT', (e.IMT * 255 + e.IMMXV // 2) // e.IMMXV)
                    for c, peso in ((3, 1), (2, S2), (1, S1), (0, 1)):
                        e.pon('IMU', e.IMT)
                        e.si(e.IMDEN, lambda c=c: (
                            self._decode(c, e.IMQ, e.IMMXV, 255),
                            e.si(ex(255) < e.IMDX, lambda: e.pon('IMDX', 255)),
                            e.pon('IMU', e.IMDX)))
                        if peso > 1:
                            p = peso
                            e.si(igual(e.IMNC, 3),
                                 lambda p=p: e.pon('IMU', e.IMU * p))
                        e.escribe(e.IMI + (self.CT + 256 * c), e.IMU)
                e.si(igual(e.IMNC, 1), lambda: (
                    e.si(igual(e.IMCS, 5), mascara, lambda: e.si(
                        igual(e.IMCS, 4), paleta, gris)),
                    e.escribe(e.IMI + self.CT, e.IMT)), varios)
                e.pon('IMI', e.IMI + 1)
            e.mientras(e.IMI < 256, uno)
        valor()
        e.si(igual(e.IMNC, 4) * (1 - e.IMGEN), lambda: tintas.tablas(
            e, self.CT, 'IMI', 'IMT'))
        e.si(igual(e.IMNC, 4) * (1 - e.IMGEN) * e.IMYCC, self._tablas_ycck)
        # RGB de 8 bits sin tocar: se suma sin pasar por las tablas
        e.pon('IMID', igual(e.IMNC, 3) * igual(e.IMMXV, 255)
              * (1 - e.IMDEN))
        e.pon('IJPL', 0)
        e.si(e.IMULT * igual(e.IMCOD, 8) * igual(e.IMFX, 1) * igual(e.IMFY, 1)
             * (1 - e.IMGEN) * (1 - (0 < e.IMNK)), self._mira_directa)
        # con luma y croma, /Decode va después de convertir
        e.si(e.IMYCC * igual(e.IMNC, 3), lambda: e.pon('IMID', 1))
        # salvo que haya que mirar el color de cada píxel
        e.pon('IMYK', e.IMYCC * igual(e.IMNC, 3) * (1 - e.IMGEN)
              * (0 < e.IMNK))

    def _fila(self):
        """Consume la fila de IMRP: predictor, muestras y reducción"""
        e = self.e
        e.pon('IMQP', e.IMRP)
        # la fila entera es copia de la anterior
        e.pon('IMK', (e.IMLN <= e.IMRP) * (0 < e.IMFILY) * igual(e.IMPRE, 1)
              * igual(e.IMCOD, 1) * igual(e.IMSG, 0))
        e.pon('IMNN', e.IMROWL)
        e.si(ex(1) < e.IMPRE, self._predictor)
        # comparar octetos cuesta mucho menos que volver a sumar las muestras
        e.si(e.IMULT * (1 - e.IMK) * (0 < e.IMFILY) * (e.IMBPC < 8)
             * igual(e.IMSG, 0),
             self._igual_que_antes)

        def a_sec():
            e.pon('IMI', 0)
            e.si(ex(self.SECFIN - 128) < e.IMSP + e.IMNN, lambda: (
                e.pon('IMNN', 0), e.pon('IMFIN', 1)))
            e.mientras(e.IMI < e.IMNN, lambda: (
                e.escribe(e.IMSP, e.lee(e.IMQP + e.IMI)),
                e.pon('IMSP', e.IMSP + 1), e.pon('IMI', e.IMI + 1)))

        def a_imagen():
            def nueva():
                self._acumula_filas()
                e.si(1 - igual(e.IMBPC, 8), self._desempaqueta)

                def general():
                    e.pon('IMGE', 1)
                    e.pon('IMGF', 0)
                    e.pon('IMGI', 0)
                    e.pon('IMGJ', self.MUE)
                e.si(e.IMGEN * (ex(1) < e.IMNC), general,
                     lambda: e.si(igual(e.IMNC, 4), self._cmyk))
                e.si(e.IMYK, self._fila_rgb)
            e.pon('IMGF', 1 + e.IMK)
            e.si(e.IMK, lambda: None, nueva)
        e.si(e.IMULT * (1 - e.IMXR), a_imagen, lambda: (
            e.si(e.IMXR, self._a_xref, a_sec),
            e.pon('IMRP', e.IMRP + e.IMROWL)))

    # --- xref stream ---
    def empieza_xref(self):
        e = self.e
        e.pon('IMXR', 1)
        e.pon('IMBPC', 8)
        e.pon('IXK', 0)
        e.pon('IXI', 0)
        self._tramo_xref()

    def _tramo_xref(self):
        """IXN, IXC = primer objeto y cuántos, del siguiente tramo que tenga"""
        e = self.e
        tramos, cuantos = self.xref['tramos']
        e.pon('IXC', 0)
        e.mientras(igual(e.IXC, 0) * (e.IXI < e.IXNT), lambda: (
            e.pon('IXN', e.lee(e.IXI + tramos)),
            e.pon('IXC', e.lee(e.IXI + (tramos + cuantos))),
            e.pon('IXI', e.IXI + 1)))

    def _a_xref(self):
        """La fila son entradas, que pueden empezar en una y acabar en otra"""
        def uno():
            e = self.e
            e.escribe(e.IXK + self.XFI, e.lee(e.IMQP + e.IMI))
            e.pon('IXK', e.IXK + 1)
            e.si(e.IXL <= e.IXK, self._entrada_xref)
        self._bucle('IMI', self.e.IMNN, uno)

    def _entrada_xref(self):
        """Las secciones van de la más nueva a la más vieja: solo se escribe el
        objeto que aún no está en la tabla.  Tipo 1, en su posición; 2, libre;
        3 + índice, en un flujo de objetos."""
        e = self.e
        x = self.xref
        e.pon('IXK', 0)
        e.pon('IXJ', self.XFI)

        def campo(n):
            e.pon('IXV', 0)
            e.pon('IXU', getattr(e, n))
            e.mientras(e.IXU, lambda: (
                e.pon('IXV', e.IXV * 256 + e.lee(e.IXJ)),
                e.pon('IXJ', e.IXJ + 1), e.pon('IXU', e.IXU - 1)))
        campo('IXW0')
        e.si(igual(e.IXW0, 0), lambda: e.pon('IXV', 1))
        e.pon('IXT', e.IXV)
        campo('IXW1')
        e.pon('IXF', e.IXV)
        campo('IXW2')

        def nueva():
            e.pon('IXV', igual(e.IXT, 2) * (e.IXV + 3) + igual(e.IXT, 1)
                  + igual(e.IXT, 0) * 2)
            e.si(e.IXV, lambda: e.pon('IXV', e.IXV + e.IXSU))
            e.escribe(e.IXN + x['tipo'], e.IXV)
            e.escribe(e.IXN + x['valor'], e.IXF)

        def suya():
            e.si(e.IXN < x['max'], lambda: e.si(
                igual(e.lee(e.IXN + x['tipo']), 0), nueva))
            e.pon('IXN', e.IXN + 1)
            e.pon('IXC', e.IXC - 1)
            e.si(igual(e.IXC, 0), self._tramo_xref)
        e.si(e.IXC, suya)

    def _acaba_fila(self):
        """Reduce la fila de IMQP, salvo que IMGF = 2, y la da por consumida"""
        e = self.e
        e.si(igual(e.IMGF, 1), self._reduce)
        e.pon('IMGF', 0)
        e.pon('IMWD', e.IMWD + e.IMWS)
        e.si(e.IMWD < e.IMW, lambda: None, self._fila_hecha)
        e.pon('IMRP', e.IMRP + e.IMROWL)
        e.si(e.IMSG, self._trozo_de_fila)

    def _fila_hecha(self):
        e = self.e
        e.pon('IMWD', 0)
        e.pon('IMREPS', e.IMREPS + 1)
        e.pon('IMRN', e.IMRN + 1)
        e.pon('IMFILY', e.IMFILY + 1)
        e.si(igual(e.IMRN, e.IMFY) + igual(e.IMFILY, e.IMH),
             self._saca_fila)
        e.si(e.IMH <= e.IMFILY, lambda: (
            e.pon('IMFIN', 1), e.pon('IMVP', e.IMRP + e.IMROWL),
            e.pon('IJLINS', 0), e.pon('IMN', 0)))

    # --- color general: lo calcula quien llama, de uno en uno ---
    def _convierte(self):
        """Pasa la fila de IMQP a un color por celda en MUE, o llena la paleta.
        Lo que no esté en la caché se pide con IMPIDE = 2."""
        e = self.e

        def pide():
            e.pon('IMGW', 1)
            e.pon('IMPIDE', 2)
            e.pon('IMSI', 0)

        def tabla():
            e.pon('IMGK', e.IMGI)
            e.pon('IMT', 256)
            e.si(e.IMBPC < 8, lambda: e.pon('IMT', e.lee(e.IMBPC + self.POT)))
            e.si(e.IMGI < e.IMT, pide, lambda: (
                e.pon('IMGE', 0), e.pon('IMGT', 1)))

        def pixel():
            def ycc():
                for k, c in enumerate(('IMCR', 'IMCG', 'IMCB')):
                    e.pon(c, e.lee(e.IMQP + k))
                self._a_rgb()
                for k, c in enumerate(('IMCR', 'IMCG', 'IMCB')):
                    e.si(igual(e.IMNC, 4), lambda c=c: (
                        e.pon('IMT', 255 - getattr(e, c)), e.pon(c, e.IMT)))
                    e.escribe(e.IMQP + k, getattr(e, c))
            e.si(e.IMYCC, ycc)
            e.pon('IMGK', 0)
            e.pon('IMK', e.IMNC)
            e.pon('IMGV', ex(0) < e.IMNK)
            e.pon('IMP', self.entradas)

            def clave():
                for k in range(4):
                    lo, hi = (getattr(e, 'IMK%d' % (2 * k + j)) for j in (0, 1))
                    e.si(igual(e.IMK + k, e.IMNC), lambda lo=lo, hi=hi: e.si(
                        (e.IMT < lo) + (hi < e.IMT), lambda: e.pon('IMGV', 0)))

            def comp():
                e.pon('IMT', e.lee(e.IMQP))
                e.si(e.IMGV, clave)
                e.si(ex(COLORES) < e.IMGM, lambda: e.pon(
                    'IMT', e.IMT // 4 * 4 + e.IMT // 64))
                e.si(ex(7) < e.IMNC, ancha, lambda: e.pon(
                    'IMGK', e.IMGK * 256 + e.IMT))
                e.pon('IMQP', e.IMQP + 1)
                e.pon('IMK', e.IMK - 1)

            def ancha():
                # no caben en una celda: su huella, y ellas a las entradas
                e.pon('IMGK', (e.IMGK + e.IMT + 1) * HUELLA)
                e.escribe(e.IMP, e.IMT)
                e.pon('IMP', e.IMP + 1)
            e.mientras(e.IMK, comp)
            e.pon('IMGS', e.IMGK % CACHE * 2 + self.CAC)

            def sale(v):
                e.escribe(e.IMGJ, v)
                e.pon('IMGJ', e.IMGJ + 1)
                e.pon('IMGI', e.IMGI + 1)
            e.si(e.IMGV, lambda: sale(ex(NADA)), lambda: e.si(
                igual(e.lee(e.IMGS), e.IMGK + 1),
                lambda: sale(e.lee(e.IMGS + 1)), pide))

        def fila():
            e.mientras((e.IMGI < e.IMWS) * (1 - e.IMGW), pixel)

            def acaba():
                e.pon('IMGE', 0)
                e.pon('IMGF', 1)
                e.pon('IMQP', self.MUE)
            e.si(1 - e.IMGW, acaba)
        e.si(igual(e.IMGE, 2), tabla, fila)

    def _color_dado(self):
        """IMGC es el color que se había pedido"""
        e = self.e
        e.pon('IMGW', 0)

        def tabla():
            e.pon('IMQ', e.IMGI * 3 + self.PALE)
            e.escribe(e.IMQ, e.IMGC % S1)
            e.escribe(e.IMQ + 1, e.IMGC // S1 % S1)
            e.escribe(e.IMQ + 2, e.IMGC // S2)

        def fila():
            e.escribe(e.IMGS, e.IMGK + 1)
            e.escribe(e.IMGS + 1, e.IMGC)
            e.escribe(e.IMGJ, e.IMGC)
            e.pon('IMGJ', e.IMGJ + 1)
            e.pon('IMGM', e.IMGM + 1)
        e.si(igual(e.IMGE, 2), tabla, fila)
        e.pon('IMGI', e.IMGI + 1)

    def _igual_que_antes(self):
        """IMK = 1 si los IMNN octetos de IMQP son los de la fila anterior"""
        e = self.e
        e.pon('IMQ', e.IMRP - e.IMROWL)
        e.si(ex(1) < e.IMPRE, lambda: e.pon('IMQ', e.IMFB))
        e.pon('IMK', 1)
        e.pon('IMI', 0)

        def grupo(n):
            def junta(p):
                v = e.lee(p + e.IMI)
                for k in range(1, n):
                    v = v * 256 + e.lee(p + e.IMI + k)
                return v

            def f():
                e.pon('IMT', junta(e.IMQP))
                e.pon('IMU', junta(e.IMQ))
                e.si(igual(e.IMT, e.IMU), lambda: e.pon('IMI', e.IMI + n),
                     lambda: e.pon('IMK', 0))
            return f
        e.mientras(e.IMK * (e.IMI + 3 < e.IMNN), grupo(4))
        e.mientras(e.IMK * (e.IMI < e.IMNN), grupo(1))

    def _predictor(self):
        """IMQP = fila sin predictor, en IMFA; IMFB es la anterior"""
        e = self.e
        e.pon('IMT', e.IMFA)
        e.pon('IMFA', e.IMFB)
        e.pon('IMFB', e.IMT)

        def tiff():
            def ocho():
                self._bucle('IMI', e.IMNN, lambda: e.escribe(
                    e.IMFA + e.IMI,
                    (e.lee(e.IMQP + e.IMI)
                     + e.lee(e.IMFA + e.IMI - e.IMBPP)) % 256))

            def dieciseis():
                def par():
                    e.pon('IMT', e.lee(e.IMQP + e.IMI) * 256
                          + e.lee(e.IMQP + e.IMI + 1)
                          + e.lee(e.IMFA + e.IMI - e.IMBPP) * 256
                          + e.lee(e.IMFA + e.IMI + 1 - e.IMBPP))
                    e.escribe(e.IMFA + e.IMI, e.IMT // 256 % 256)
                    e.escribe(e.IMFA + e.IMI + 1, e.IMT % 256)
                self._bucle('IMI', e.IMNN, par, 2)

            def trozos(n):
                """IMU: las muestras de un píxel, a 4 bits; IMNX, su peso"""
                t = 1 << n

                def octeto():
                    e.pon('IMC', e.lee(e.IMQP + e.IMI))
                    e.pon('IMB', 0)
                    for k in range(8 // n - 1, -1, -1):
                        v = e.IMC if k == 0 else e.IMC // (1 << n * k)
                        e.pon('IMA', (v % t + e.IMU // e.IMNX) % t)
                        e.pon('IMU', e.IMU % e.IMNX * 16 + e.IMA)
                        e.pon('IMB', e.IMB * t + e.IMA)
                    e.escribe(e.IMFA + e.IMI, e.IMB)
                return lambda: self._bucle('IMI', e.IMNN, octeto)

            def sueltos():
                e.pon('IMU', 0)
                e.pon('IMNX', 1)
                e.pon('IMP', 1)
                e.mientras(e.IMP < e.IMCLSN, lambda: (
                    e.pon('IMNX', e.IMNX * 16), e.pon('IMP', e.IMP + 1)))
                for n in (1, 2, 4):
                    e.si(igual(e.IMBPN, n), trozos(n))

            def muchos():
                """más de ocho por píxel: el anterior, en MUE"""
                self._bucle('IMI', e.IMCLSN,
                            lambda: e.escribe(e.IMI + self.MUE, 0))
                e.pon('IMP', self.MUE)
                e.pon('IMNX', e.lee(8 - e.IMBPN + self.POT))
                e.pon('IMU', e.lee(e.IMBPN + self.POT))

                def octeto():
                    e.pon('IMC', e.lee(e.IMQP + e.IMI))
                    e.pon('IMB', 0)
                    e.pon('IMT', e.IMNX)

                    def una():
                        e.pon('IMA', (e.IMC // e.IMT + e.lee(e.IMP)) % e.IMU)
                        e.escribe(e.IMP, e.IMA)
                        e.pon('IMP', e.IMP + 1)
                        e.si(igual(e.IMP, e.IMCLSN + self.MUE),
                             lambda: e.pon('IMP', self.MUE))
                        e.pon('IMB', e.IMB * e.IMU + e.IMA)
                        e.pon('IMT', e.IMT // e.IMU)
                    e.mientras(e.IMT, una)
                    e.escribe(e.IMFA + e.IMI, e.IMB)
                self._bucle('IMI', e.IMNN, octeto)
            e.si(e.IMBPN < 8, lambda: e.si(
                e.IMCLSN < 9, sueltos, muchos), lambda: e.si(
                igual(e.IMBPN, 8), ocho, dieciseis))

        def png():
            e.pon('IMFT', e.lee(e.IMQP))
            e.pon('IMQP', e.IMQP + 1)
            e.pon('IMNN', e.IMNN - 1)
            crudo = e.lee(e.IMQP + e.IMI)
            izq = e.lee(e.IMFA + e.IMI - e.IMBPP)
            arr = e.lee(e.IMFB + e.IMI)

            def con(v):
                return lambda: self._bucle('IMI', e.IMNN, lambda: e.escribe(
                    e.IMFA + e.IMI, v() % 256))

            def paeth():
                def uno():
                    e.pon('IMA', izq)
                    e.pon('IMB', arr)
                    e.pon('IMC', e.lee(e.IMFB + e.IMI - e.IMBPP))
                    # pa = |b-c|, pb = |a-c|, pc = |a+b-2c|
                    for d, x, y in (('IMP', e.IMB, e.IMC), ('IMU', e.IMA, e.IMC),
                                    ('IMT', e.IMA + e.IMB, e.IMC * 2)):
                        e.si(x < y, lambda d=d, x=x, y=y: e.pon(d, y - x),
                             lambda d=d, x=x, y=y: e.pon(d, x - y))
                    e.si((e.IMP <= e.IMU) * (e.IMP <= e.IMT), lambda: None,
                         lambda: e.si(e.IMU <= e.IMT,
                                      lambda: e.pon('IMA', e.IMB),
                                      lambda: e.pon('IMA', e.IMC)))
                    e.escribe(e.IMFA + e.IMI, (crudo + e.IMA) % 256)
                self._bucle('IMI', e.IMNN, uno)
            e.si(igual(e.IMFT, 1), con(lambda: crudo + izq))
            e.si(igual(e.IMFT, 2), con(lambda: crudo + arr))
            e.si(igual(e.IMFT, 3), con(lambda: (izq + arr) // 2 + crudo))
            e.si(igual(e.IMFT, 4), paeth)
            e.si(igual(e.IMFT, 0) + (ex(4) < e.IMFT), con(lambda: crudo + 0))
        e.si(igual(e.IMPRE, 2), tiff, png)
        e.pon('IMQP', e.IMFA)

    def _desempaqueta(self):
        """Muestras de 1, 2, 4 o 16 bits a una por celda en MUE"""
        e = self.e
        e.pon('IMU', e.IMWS * e.IMNC)
        e.pon('IMI', 0)

        def alto():
            e.mientras(e.IMI < e.IMU, lambda: (
                e.escribe(e.IMI + self.MUE, e.lee(e.IMI * 2 + e.IMQP)),
                e.pon('IMI', e.IMI + 1)))

        def trozos(n):
            def f():
                def octeto():
                    e.pon('IMT', e.lee(e.IMQP))
                    e.pon('IMQP', e.IMQP + 1)
                    for k in range(8 // n):
                        d = 1 << (8 - n * (k + 1))
                        v = e.IMT if d == 1 else e.IMT // d
                        e.escribe(e.IMI + (self.MUE + k),
                                  v if k == 0 else v % (1 << n))
                    e.pon('IMI', e.IMI + 8 // n)
                e.mientras(e.IMI < e.IMU, octeto)
            return f
        e.si(igual(e.IMBPC, 16), alto)
        for n in (1, 2, 4):
            e.si(igual(e.IMBPC, n), trozos(n))
        e.pon('IMQP', self.MUE)

    def _tablas_ycck(self):
        """Las de tintas para lo que sale de luma y croma: topado y al revés"""
        e = self.e
        for c in range(3):
            self._bucle('IMI', 768, lambda c=c: (
                e.pon('IMT', 255),
                e.si(ex(255) < e.IMI, lambda: e.si(
                    e.IMI < 512, lambda: e.pon('IMT', ex(511) - e.IMI),
                    lambda: e.pon('IMT', 0))),
                e.escribe(e.IMI + (self.CTY + 768 * c),
                          e.lee(e.IMT + (self.CT + 256 * c)))))

    def _tintas_o_igual(self):
        """_tintas en IMK, salvo si es el color de antes, que está en IMP"""
        e = self.e
        e.pon('IMQ', ((e.IMCR * 256 + e.IMCG) * 256 + e.IMCB) * 256 + e.IMCK)
        e.si(igual(e.IMQ, e.IMP), lambda: None, lambda: (
            e.pon('IMP', e.IMQ), self._tintas('IMK')))

    def _tintas(self, dst):
        """IMCR IMCG IMCB IMCK, como están en la imagen, a 2^12 dst"""
        e = self.e
        cuatro = 'IMCR', 'IMCG', 'IMCB', 'IMCK'

        def ycck():
            e.pon('IMA', e.IMCR * 65536 + (32768 + 256 * 65536))
            e.pon('IMT', e.IMCB)
            e.pon('IMU', e.IMCG)
            for k, v in enumerate((
                    e.IMT * 91881 + e.IMA - 128 * 91881,
                    e.IMA + 128 * (22554 + 46802) - e.IMU * 22554 - e.IMT * 46802,
                    e.IMU * 116130 + e.IMA - 128 * 116130)):
                e.pon(cuatro[k], e.lee(v // 65536 + (self.CTY + 768 * k)))
        e.si(e.IMYCC, ycck, lambda: [
            e.pon(c, e.lee(getattr(e, c) + (self.CT + 256 * k)))
            for k, c in enumerate(cuatro[:3])])
        e.pon('IMCK', e.lee(e.IMCK + (self.CT + 768)))
        tintas.rapido(e, cuatro, dst, ['IMTP%d' % k for k in range(6)])

    def _cmyk(self):
        """Fila CMYK (o YCCK) a RGB en MUE"""
        e = self.e
        e.pon('IMI', 0)
        e.pon('IMJ', self.MUE)
        e.pon('IMP', P32)

        def uno():
            for k, c in enumerate(('IMCR', 'IMCG', 'IMCB', 'IMCK')):
                e.pon(c, e.lee(e.IMQP + k))
            self._tintas_o_igual()
            for k in range(3):
                e.escribe(e.IMJ + k, e.IMK // (1 << 12 * k) % 4096)
            e.pon('IMQP', e.IMQP + 4)
            e.pon('IMJ', e.IMJ + 3)
            e.pon('IMI', e.IMI + 1)
        e.mientras(e.IMI < e.IMWS, uno)
        e.pon('IMQP', self.MUE)

    def _fila_rgb(self):
        """Fila de luma y croma a RGB en MUE"""
        e = self.e
        e.pon('IMJ', self.MUE)
        e.pon('IMI', 0)
        tres = ('IMCR', 'IMCG', 'IMCB')

        def uno():
            for k, c in enumerate(tres):
                e.pon(c, e.lee(e.IMQP + k))
            self._a_rgb()
            for k, c in enumerate(tres):
                e.escribe(e.IMJ + k, getattr(e, c))
            e.pon('IMQP', e.IMQP + 3)
            e.pon('IMJ', e.IMJ + 3)
            e.pon('IMI', e.IMI + 1)
        e.mientras(e.IMI < e.IMWS, uno)
        e.pon('IMQP', self.MUE)

    def _a_rgb(self):
        """IMCR, IMCG, IMCB: de luma y croma a RGB"""
        e = self.e
        s = 1 << 26
        e.pon('IMA', e.IMCR * 65536 + (32768 + s))
        e.pon('IMT', e.IMCB)
        e.pon('IMU', e.IMCG)

        def fija(d, v):
            e.pon('IMB', v)
            e.si(e.IMB < s, lambda: e.pon(d, 0), lambda: (
                e.pon('IMB', (e.IMB - s) // 65536),
                e.si(ex(255) < e.IMB, lambda: e.pon('IMB', 255)),
                e.pon(d, e.IMB)))
        fija('IMCR', e.IMT * 91881 + e.IMA - 128 * 91881)
        fija('IMCG', e.IMA + 128 * (22554 + 46802) - e.IMU * 22554 - e.IMT * 46802)
        fija('IMCB', e.IMU * 116130 + e.IMA - 128 * 116130)

    def _reduce(self):
        """RS = sumas horizontales de la fila de IMQP, de FX en FX muestras"""
        e = self.e
        e.pon('IMD', e.IMWD // e.IMFX)
        e.pon('IMU', e.IMWS)
        e.pon('IMDE', e.IMDW)
        e.si(e.IMSG, lambda: e.pon(
            'IMDE', e.IMD + (e.IMWS + e.IMFX - 1) // e.IMFX))

        def bloque(paso, valor, junto=4):
            """suma `valor(desplazamiento)` por cada píxel"""
            def f():
                def columna():
                    e.pon('IMNX', e.IMFX)
                    e.si(e.IMU < e.IMNX, lambda: e.pon('IMNX', e.IMU))
                    e.pon('IMU', e.IMU - e.IMNX)
                    e.pon('IMACU', 0)

                    def varios():
                        for k in range(junto):
                            e.pon('IMACU', e.IMACU + valor(k * paso))
                        e.pon('IMQP', e.IMQP + junto * paso)
                        e.pon('IMNX', e.IMNX - junto)

                    def uno():
                        e.pon('IMACU', e.IMACU + valor(0))
                        e.pon('IMQP', e.IMQP + paso)
                        e.pon('IMNX', e.IMNX - 1)
                    e.mientras(ex(junto - 1) < e.IMNX, varios)
                    e.mientras(e.IMNX, uno)
                    e.escribe(e.IMD + self.RS, e.IMACU)
                    e.pon('IMD', e.IMD + 1)
                e.mientras(e.IMD < e.IMDE, columna)
            return f

        def q(k):
            return e.lee(e.IMQP + k)
        uno = bloque(1, lambda k: e.lee(q(k) + self.CT))
        directo = bloque(3, lambda k: q(k) + q(k + 1) * S1 + q(k + 2) * S2)
        tablas = bloque(3, lambda k: e.lee(q(k) + self.CT)
                        + e.lee(q(k + 1) + (self.CT + 256))
                        + e.lee(q(k + 2) + (self.CT + 512)))

        def con_clave():
            """/Mask por color: solo suman las muestras fuera del intervalo"""
            def columna():
                e.pon('IMNX', e.IMFX)
                e.si(e.IMU < e.IMNX, lambda: e.pon('IMNX', e.IMU))
                e.pon('IMU', e.IMU - e.IMNX)
                e.pon('IMACU', 0)
                e.pon('IMA', 0)

                def pixel():
                    e.pon('IMT', 1)
                    e.pon('IMB', 0)
                    for c in range(3):
                        def comp(c=c):
                            e.pon('IMC', q(c))
                            lo, hi = (getattr(e, 'IMK%d' % (2 * c + k))
                                      for k in (0, 1))
                            e.si((e.IMC < lo) + (hi < e.IMC),
                                 lambda: e.pon('IMT', 0))
                            e.pon('IMB', e.lee(e.IMC + (self.CT + 256 * c))
                                  + e.IMB)
                        if c:
                            e.si(igual(e.IMNC, 3), comp)
                        else:
                            comp()
                    e.si(1 - e.IMT, lambda: (
                        e.pon('IMACU', e.IMACU + e.IMB),
                        e.pon('IMA', e.IMA + 1)))
                    e.pon('IMQP', e.IMQP + e.IMNC)
                    e.pon('IMNX', e.IMNX - 1)
                e.mientras(e.IMNX, pixel)
                e.escribe(e.IMD + self.RS, e.IMACU)
                e.escribe(e.IMD + self.RN, e.IMA)
                e.pon('IMD', e.IMD + 1)
            e.mientras(e.IMD < e.IMDE, columna)
        ya = bloque(1, q)

        def ya_clave():
            def columna():
                e.pon('IMNX', e.IMFX)
                e.si(e.IMU < e.IMNX, lambda: e.pon('IMNX', e.IMU))
                e.pon('IMU', e.IMU - e.IMNX)
                e.pon('IMACU', 0)
                e.pon('IMA', 0)

                def pixel():
                    e.pon('IMB', q(0))
                    e.si(e.IMB < NADA, lambda: (
                        e.pon('IMACU', e.IMACU + e.IMB),
                        e.pon('IMA', e.IMA + 1)))
                    e.pon('IMQP', e.IMQP + 1)
                    e.pon('IMNX', e.IMNX - 1)
                e.mientras(e.IMNX, pixel)
                e.escribe(e.IMD + self.RS, e.IMACU)
                e.escribe(e.IMD + self.RN, e.IMA)
                e.pon('IMD', e.IMD + 1)
            e.mientras(e.IMD < e.IMDE, columna)
        e.si(e.IMGEN * (ex(1) < e.IMNC), lambda: e.si(
            e.IMNK, ya_clave, ya), lambda: e.si(
            e.IMNK, con_clave, lambda: e.si(
                igual(e.IMNC, 1), uno, lambda: e.si(
                    e.IMID + igual(e.IMNC, 4), directo, tablas))))

    def _acumula_filas(self):
        """AC += RS * veces que ha salido la fila"""
        e = self.e

        def suma():
            self._bucle('IMI', e.IMDW, lambda: e.escribe(
                e.IMI + self.AC,
                e.lee(e.IMI + self.RS) * e.IMREPS + e.lee(e.IMI + self.AC)))
            e.si(e.IMNK, lambda: self._bucle(
                'IMI', e.IMDW, lambda: e.escribe(
                    e.IMI + self.AN,
                    e.lee(e.IMI + self.RN) * e.IMREPS
                    + e.lee(e.IMI + self.AN))))
        e.si(e.IMREPS, suma)
        e.pon('IMREPS', 0)

    def _saca_fila(self):
        """Fila terminada del almacén: R + 2^12 G + 2^24 B + 2^36 A"""
        e = self.e
        self._acumula_filas()

        def una():
            e.pon('IMNX', e.IMW - e.IMI * e.IMFX)
            e.si(e.IMFX < e.IMNX, lambda: e.pon('IMNX', e.IMFX))
            e.pon('IMNX', e.IMNX * e.IMRN)
            e.pon('IMACU', e.lee(e.IMI + self.AC))
            e.escribe(e.IMI + self.AC, 0)
            e.pon('IMP', e.IMNX // 2)
            e.pon('IMCR', (e.IMACU % S1 + e.IMP) // e.IMNX)
            e.pon('IMACU', e.IMACU // S1)
            e.pon('IMCG', (e.IMACU % S1 + e.IMP) // e.IMNX)
            e.pon('IMCB', (e.IMACU // S1 + e.IMP) // e.IMNX)

            def ycc():
                self._a_rgb()
                for k, c in enumerate(('IMCR', 'IMCG', 'IMCB')):
                    e.si(e.IMDEN, lambda k=k, c=c: (
                        self._decode(k, getattr(e, c), ex(255), 255),
                        e.si(ex(255) < e.IMDX, lambda: e.pon('IMDX', 255)),
                        e.pon(c, e.IMDX)))
            e.si(e.IMYCC * igual(e.IMNC, 3) * (1 - e.IMGEN) * (1 - e.IMYK),
                 ycc)
            tres = ('IMCR', 'IMCG', 'IMCB')
            e.si(e.IMPF * igual(e.IMNC, 3), lambda: perfiles.aplica(
                e, e.IMPF, self.vuelta, tres, tres, ('IMT', 'IMU', 'IMQ')))
            e.pon('IMA', 255)

            def clave():
                e.pon('IMA', (e.lee(e.IMI + self.AN) * 255 + e.IMP) // e.IMNX)
                e.escribe(e.IMI + self.AN, 0)
            e.si(e.IMNK, clave)
            e.escribe(e.IMOP, ((e.IMA * 4096 + e.IMCB) * 4096 + e.IMCG) * 4096
                      + e.IMCR)
            e.pon('IMOP', e.IMOP + 1)
        self._bucle('IMI', e.IMDW, una)
        e.pon('IMRN', 0)

    def _cierra(self):
        """Registra el almacén que acaba de llenarse"""
        e = self.e

        def pon(a, w, h, b, u, v):
            # lados en 1/256 de celda del almacén
            e.pon(w, e.IMDW)
            e.pon(h, e.IMDH)
            e.pon(b, e.IMALM)
            e.pon(u, e.IMEXU // e.IMFX)
            e.pon(v, e.IMEXV // e.IMFY)
            e.pon(a, 0 < e.IMFILY)

        def imagen():
            pon('IMHAY', 'IMAW', 'IMAH', 'IMAB', 'IMAU', 'IMAV')
            e.pon('IMSOLO', igual(e.IMCS, 5))
        e.si(e.IMLISTO, lambda: e.si(e.IMPASO, lambda: pon(
            'IMHAYM', 'IMMW', 'IMMH', 'IMMB', 'IMMU', 'IMMV'), imagen),
            lambda: e.pon('IMERR', 1))
        # ni una fila: que lo intente otra ruta
        e.si(igual(e.IMFILY, 0), lambda: e.pon('IMERR', 1))

    # --- JPEG ---
    def _jpeg(self):
        e = self.e
        e.si(e.IJSC, lambda: e.si(igual(e.IJCOE, 1), self._barrido,
                                  self._entropia), self._marcador)

    def _dos(self, k):
        e = self.e
        return e.lee(e.IMLP + k) * 256 + e.lee(e.IMLP + k + 1)

    def _marcador(self):
        e = self.e

        def mal():
            e.pon('IMERR', 1)
            e.pon('IMFIN', 1)

        def segmento():
            e.pon('IJM', e.lee(e.IMLP + 1))

            def suelto():
                e.pon('IMLP', e.IMLP + 2)
                # EOI
                e.si(igual(e.IJM, 217), lambda: e.pon('IMFIN', 1))

            def largo():
                e.pon('IJSIG', self._dos(2) + e.IMLP + 2)
                e.pon('IMLP', e.IMLP + 4)
                e.si(igual(e.IJM, 219), dqt)
                e.si(igual(e.IJM, 196), dht)
                e.si((ex(191) < e.IJM) * (e.IJM < 195), sof)
                e.si((ex(194) < e.IJM) * (e.IJM < 208)
                     * (1 - igual(e.IJM, 196)) * (1 - igual(e.IJM, 200))
                     * (1 - igual(e.IJM, 204)), mal)
                e.si(igual(e.IJM, 221), lambda: e.pon('IJDRI', self._dos(0)))
                e.si(igual(e.IJM, 238), adobe)
                e.si(igual(e.IJM, 218), lambda: e.si(e.IJSOF, sos, mal))
                e.pon('IMLP', e.IJSIG)
            e.si(igual(e.IJM, 255), lambda: e.pon('IMLP', e.IMLP + 1),
                 lambda: e.si(igual(e.IJM, 0) + igual(e.IJM, 1)
                              + (ex(207) < e.IJM) * (e.IJM < 218),
                              suelto, largo))

        def adobe():
            e.si(igual(self._dos(0), 0x4164) * igual(self._dos(2), 0x6F62)
                 * (e.IMLP + 11 < e.IJSIG),
                 lambda: e.pon('IJADO', e.lee(e.IMLP + 11) + 1))

        def dqt():
            def una():
                e.pon('IMA', e.lee(e.IMLP))
                e.pon('IMLP', e.IMLP + 1)
                e.pon('IMQ', e.IMA % 4 * 64 + self.QT)
                e.pon('IMB', ex(15) < e.IMA)

                def valor():
                    e.pon('IMT', e.lee(e.IMLP))
                    e.pon('IMLP', e.IMLP + 1)
                    e.si(e.IMB, lambda: (
                        e.pon('IMT', e.IMT * 256 + e.lee(e.IMLP)),
                        e.pon('IMLP', e.IMLP + 1)))
                    e.escribe(e.IMQ + e.IMI, e.IMT)
                self._bucle('IMI', 64, valor)
            e.mientras(e.IMLP < e.IJSIG, una)

        def dht():
            """entrada = 2^largo + 2^17 * 2^bits + 2^34 * ceros"""
            def una():
                e.pon('IMA', e.lee(e.IMLP))
                e.pon('IMQ', (e.IMA // 16 % 2 * 4 + e.IMA % 4) * PASO_HUF
                      + self.HUF)
                e.pon('IMJ', e.IMLP + 17)       # símbolos
                e.pon('IMD', 0)                 # código, a 16 bits
                e.pon('IMP', 32768)
                e.pon('IMU', 2)

                def largo():
                    e.pon('IMK', e.lee(e.IMLP + 1 + e.IMI))

                    def simbolo():
                        e.pon('IMT', e.lee(e.IMJ))
                        e.pon('IMT', e.lee(e.IMT % 16 + self.POT) * P17
                              + e.IMT // 16 * P34 + e.IMU)

                        def corto():
                            e.pon('IMC', e.IMD // 16 + e.IMQ)
                            e.pon('IMR', e.IMP // 16)
                            e.mientras(e.IMR, lambda: (
                                e.escribe(e.IMC, e.IMT),
                                e.pon('IMC', e.IMC + 1),
                                e.pon('IMR', e.IMR - 1)))

                        def largo_():
                            e.escribe(e.IMD // 16 + e.IMQ, 0)
                            e.pon('IMC', e.IMD + e.IMQ + 2 * HUF12)
                            e.pon('IMR', e.IMP)
                            e.mientras(e.IMR, lambda: (
                                e.escribe(e.IMC, e.IMT),
                                e.pon('IMC', e.IMC + 1),
                                e.pon('IMR', e.IMR - 1)))
                        # los que sobran, en un fichero roto, no van
                        e.si(e.IMD < 65536, lambda: e.si(
                            e.IMI < 12, corto, largo_))
                        e.pon('IMD', e.IMD + e.IMP)
                        e.pon('IMJ', e.IMJ + 1)
                        e.pon('IMK', e.IMK - 1)
                    e.mientras(e.IMK, simbolo)
                    e.pon('IMP', e.IMP // 2)
                    e.pon('IMU', e.IMU * 2)
                self._bucle('IMI', 16, largo)

                def resto():
                    e.pon('IMC', (e.IMD + 15) // 16)
                    e.mientras(e.IMC < HUF12, lambda: (
                        e.escribe(e.IMC + e.IMQ, 0), e.pon('IMC', e.IMC + 1)))
                    e.mientras(e.IMD < 65536, lambda: (
                        e.escribe(e.IMD + e.IMQ + 2 * HUF12, 0),
                        e.pon('IMD', e.IMD + 1)))
                e.si(e.IMD < 65536, resto)
                e.pon('IMLP', e.IMJ)
                self._olvida(e.IMQ)

            e.mientras(e.IMLP < e.IJSIG, una)

        def sof():
            e.pon('IJPRO', igual(e.IJM, 194))
            # lo recordado depende de si es progresivo
            self._bucle('IMI', 8, lambda: self._olvida(
                e.IMI * PASO_HUF + self.HUF))
            e.pon('IMA', e.lee(e.IMLP))
            e.pon('IMH', self._dos(1))
            e.pon('IMW', self._dos(3))
            e.pon('IJNC', e.lee(e.IMLP + 5))
            e.si((1 - igual(e.IMA, 8)) + igual(e.IMW, 0) + igual(e.IMH, 0)
                 + (1 - igual(e.IJNC, 1) - igual(e.IJNC, 3) - igual(e.IJNC, 4)),
                 mal)
            e.pon('IJHM', 1)
            e.pon('IJVM', 1)
            e.pon('IMI', 0)

            def comp():
                e.pon('IMQ', e.IMI * 8 + self.JC)
                e.pon('IMJ', e.IMI * 3 + e.IMLP + 6)
                e.pon('IMT', e.lee(e.IMJ + 1))
                e.pon('IMA', e.IMT // 16)
                e.pon('IMB', e.IMT % 16)
                e.si(igual(e.IJNC, 1), lambda: (e.pon('IMA', 1), e.pon('IMB', 1)))
                e.si(igual(e.IMA, 0) + igual(e.IMB, 0) + (ex(4) < e.IMA)
                     + (ex(4) < e.IMB), mal)
                e.escribe(e.IMQ, e.IMA)
                e.escribe(e.IMQ + 1, e.IMB)
                e.escribe(e.IMQ + 2, e.lee(e.IMJ + 2) % 4 * 64 + self.QT)
                e.escribe(e.IMI * 8 + self.JX + 4, e.lee(e.IMJ))
                e.si(e.IJHM < e.IMA, lambda: e.pon('IJHM', e.IMA))
                e.si(e.IJVM < e.IMB, lambda: e.pon('IJVM', e.IMB))
                e.pon('IMI', e.IMI + 1)
            e.mientras((e.IMI < e.IJNC) * (e.IMI < 4), comp)

            def coeficientes():
                e.pon('IMQ', e.IMI * 8 + self.JC)
                e.pon('IMJ', e.IMI * 8 + self.JX)
                e.pon('IMA', e.lee(e.IMQ))
                e.pon('IMB', e.lee(e.IMQ + 1))
                e.escribe(e.IMJ, e.IJBC)
                e.pon('IMT', e.IJMX * e.IMA)
                e.escribe(e.IMJ + 1, e.IMT)
                e.pon('IJBC', e.IMT * e.IJMF * e.IMB * 16 + e.IJBC)
                e.pon('IMP', e.IMT * e.IMB * 64 + e.IMP)
                # si va solo en un barrido no trae los bloques de relleno
                e.escribe(e.IMJ + 2, (e.IMW * e.IMA + e.IJHM * 8 - 1)
                          // (e.IJHM * 8))
                e.escribe(e.IMJ + 3, (e.IMH * e.IMB + e.IJVM * 8 - 1)
                          // (e.IJVM * 8))

            def monta():
                # a escala 1/8 basta el DC cuando se va a reducir al menos eso
                e.pon('IJB8', 8)
                e.pon('IJMX', (e.IMW + e.IJHM * 8 - 1) // (e.IJHM * 8))
                e.pon('IJMF', (e.IMH + e.IJVM * 8 - 1) // (e.IJVM * 8))
                e.pon('IJBC', self.COE)
                e.pon('IMP', 0)             # celdas de los planos
                self._bucle('IMI', e.IJNC, coeficientes)
                # sin sitio para ellos, del progresivo solo se ve el primer DC
                # y si una fila de MCU no cabe entera, lo mismo
                # si se va a ver más pequeña, se saca ya a los octavos justos
                for n in ESCALAS:
                    cabe = (e.IMPXU * 8 <= e.IMW * n) * (e.IMPXV * 8 <= e.IMH * n)
                    if 8 % n:
                        # en gris, que suele ser texto escaneado, no: entre
                        # escalas que no casan, las letras bailan de nítidas
                        cabe = cabe * (ex(1) < e.IJNC)
                    e.si(cabe, lambda n=n: e.pon('IJB8', n))
                e.si(e.IJPRO * (ex(self.COEFIN) < e.IJBC)
                     + (ex((self.LINEA - self.PLA) * 64) < e.IMP * e.IJB8
                        * e.IJB8 * (1 + (e.IJB8 < 5)))
                     + (e.IMPXU * 8 <= e.IMW) * (e.IMPXV * 8 <= e.IMH),
                     lambda: e.pon('IJB8', 1))
                e.pon('IMP', self.PLA)

                def plano():
                    e.pon('IMQ', e.IMI * 8 + self.JC)
                    e.pon('IMJ', e.IMI * 8 + self.JE)
                    for k in range(2):
                        e.escribe(e.IMJ + k, e.lee(e.IMQ + k))
                    e.pon('IMK', e.IJB8)

                    def doble():
                        # la que viene a media resolución, al doble
                        e.pon('IMK', e.IJB8 * 2)
                        for k in range(2):
                            e.escribe(e.IMJ + k, e.lee(e.IMQ + k) * 2)
                    e.si((ex(1) < e.IJB8) * (e.IJB8 < 5)
                         * (e.lee(e.IMQ) * 2 <= e.IJHM)
                         * (e.lee(e.IMQ + 1) * 2 <= e.IJVM), doble)
                    e.escribe(e.IMJ + 2, e.IMK)
                    e.escribe(e.IMQ + 5, e.IMP)
                    e.pon('IMT', e.IJMX * e.lee(e.IMQ) * e.IMK)
                    e.escribe(e.IMQ + 7, e.IMT)
                    e.pon('IMP', e.IMT * e.lee(e.IMQ + 1) * e.IMK + e.IMP)
                self._bucle('IMI', e.IJNC, plano)
                e.si(ex(self.LINEA) < e.IMP, mal)
                # las componentes no son las del espacio de color
                e.si(e.IMGEN * (1 - igual(e.IMNC, e.IJNC)), mal)
                # con la escala, la imagen que se ve es la de los DC
                def encoge():
                    e.pon('IMEXU', e.IMW * 32 * e.IJB8)
                    e.pon('IMEXV', e.IMH * 32 * e.IJB8)
                    e.pon('IMW', (e.IMW * e.IJB8 + 7) // 8)
                    e.pon('IMH', (e.IMH * e.IJB8 + 7) // 8)
                e.si(e.IJB8 < 8, encoge)
                e.pon('IMNC', e.IJNC)
                e.pon('IMBPC', 8)
                e.si(igual(e.IJNC, 3), lambda: e.pon('IMCS', 2))
                e.si(igual(e.IJNC, 4), lambda: e.pon('IMCS', 3))
                e.si(igual(e.IJNC, 1) * (1 - igual(e.IMCS, 4))
                     * (1 - igual(e.IMCS, 5)), lambda: e.pon('IMCS', 1))
                e.pon('IJSOF', 1)
            e.si(1 - e.IMERR, monta)

        def sos():
            # las componentes del barrido, por su identificador
            e.pon('IMA', e.lee(e.IMLP))
            e.pon('IMB', 0)

            def comp():
                e.pon('IMJ', e.IMI * 8 + self.JX)
                e.escribe(e.IMJ + 5, 0)

                def busca():
                    e.pon('IMT', e.IMK * 2 + e.IMLP + 1)

                    def suya():
                        e.pon('IMT', e.lee(e.IMT + 1))
                        e.pon('IMQ', e.IMI * 8 + self.JC)
                        e.escribe(e.IMJ + 5, 1)
                        e.escribe(e.IMQ + 3, e.IMT // 16 % 4 * PASO_HUF + self.HUF)
                        e.escribe(e.IMQ + 4, (e.IMT % 4 + 4) * PASO_HUF + self.HUF)
                        e.pon('IMB', e.IMB + 1)
                        e.pon('IMK', 4)
                    e.si(igual(e.lee(e.IMT), e.lee(e.IMJ + 4)), suya)
                e.si(e.IMA < 5, lambda: self._bucle('IMK', e.IMA, busca))
            self._bucle('IMI', e.IJNC, comp)
            e.si(igual(e.IMB, 0) + (1 - igual(e.IMA, e.IMB)), mal)
            e.pon('IMQ', e.IMA * 2 + e.IMLP + 1)
            e.pon('IJSS', e.lee(e.IMQ))
            e.pon('IJSE', e.lee(e.IMQ + 1))
            e.pon('IJAH', e.lee(e.IMQ + 2) // 16)
            e.pon('IJAL', e.lee(e.lee(e.IMQ + 2) % 16 + self.POT))
            e.si(1 - e.IJPRO, lambda: (e.pon('IJAL', 1), e.pon('IJAH', 0),
                                       e.pon('IJSS', 0), e.pon('IJSE', 63)))
            e.si((ex(63) < e.IJSE) + (e.IJSE < e.IJSS), mal)
            e.si(igual(e.IJCOE, 0), primero)
            e.si(1 - e.IMERR, lambda: (
                e.si(e.IJCOE, barrido, lambda: self._lista_bloques(0)),
                e.pon('IJSC', 1), e.pon('IJMC', 0), e.pon('IJB', 0),
                e.pon('IJLINS', 0), self._reinicia_entropia(),
                # a un octavo solo se ve el DC: los demás barridos, de largo
                e.si(igual(e.IJB8, 1) * igual(e.IJCOE, 1) * (0 < e.IJSS),
                     lambda: e.pon('IJSC', 0))))

        def primero():
            # ColorTransform: lo que diga Adobe, si no /DecodeParms, si no
            # 1 con tres componentes y 0 con cuatro
            e.pon('IMYCC', igual(e.IJNC, 3))
            e.si(e.IMCT, lambda: e.pon('IMYCC', ex(1) < e.IMCT))
            e.si(e.IJADO, lambda: e.pon('IMYCC', ex(1) < e.IJADO))
            e.si(igual(e.IJNC, 1), lambda: e.pon('IMYCC', 0))
            # sin Adobe, los identificadores «RGB» son RGB
            e.si(igual(e.IJNC, 3) * igual(e.IJADO, 0) * igual(e.IMCT, 0)
                 * igual(e.lee(self.JX + 4), 82)
                 * igual(e.lee(self.JX + 12), 71)
                 * igual(e.lee(self.JX + 20), 66), lambda: e.pon('IMYCC', 0))

            # varios barridos: primero todos los coeficientes
            def guarda():
                e.pon('IJCOE', 1)
                self._bucle('IMI', e.IJBC - self.COE,
                            lambda: e.escribe(e.IMI + self.COE, CERO4))
            e.si(e.IJPRO + (1 - igual(e.IMB, e.IJNC)), lambda: e.si(
                ex(self.COEFIN) < e.IJBC,
                lambda: e.si(1 - igual(e.IMB, e.IJNC), mal), guarda))

        def barrido():
            """Bloques y avances de un barrido que va a los coeficientes"""
            e.pon('IJX', e.IJMX)
            e.pon('IJY', e.IJMF)
            e.pon('IJMY', 0)
            self._lista_bloques(1)

            def sola():
                def comp():
                    e.pon('IMQ', e.IMI * 8 + self.JX)
                    e.si(e.lee(e.IMQ + 5), lambda: (
                        e.pon('IJX', e.lee(e.IMQ + 2)),
                        e.pon('IJY', e.lee(e.IMQ + 3)),
                        e.escribe(e.IMQ + 6, 16),
                        e.escribe(e.IMQ + 7, e.lee(e.IMQ + 1) * 16)))
                self._bucle('IMI', e.IJNC, comp)
                e.pon('IJNB', 1)
            e.si(igual(e.lee(e.IMLP), 1), sola)
        # lo que no sea FF se salta
        e.mientras((e.IMLP < e.IMTOPE) * (1 - igual(e.lee(e.IMLP), 255)),
                   lambda: e.pon('IMLP', e.IMLP + 1))
        e.si(e.IMLP < e.IMTOPE, segmento)

    def _lista_bloques(self, solo):
        """Bloques de un MCU; `solo`, los de las componentes del barrido"""
        e = self.e
        e.pon('IJNB', 0)

        def bloques():
            e.pon('IMQ', e.IMI * 8 + self.JC)
            e.pon('IMP', e.IMI * 8 + self.JX)
            e.escribe(e.IMP + 6, e.lee(e.IMQ) * 16)
            e.escribe(e.IMP + 7, e.lee(e.IMP + 1) * e.lee(e.IMQ + 1) * 16)

            def alto():
                def ancho():
                    e.pon('IMT', e.IJNB * 4 + self.BL)
                    e.escribe(e.IMT, e.IMQ)
                    e.escribe(e.IMT + 1, (
                        e.IMJ * e.lee(e.IMQ + 7) + e.IMK)
                        * e.lee(e.IMI * 8 + self.JE + 2) + e.lee(e.IMQ + 5))
                    e.escribe(e.IMT + 2, e.lee(e.IMQ)
                              * e.lee(e.IMI * 8 + self.JE + 2))
                    e.escribe(e.IMT + 3, (
                        e.IMJ * e.lee(e.IMP + 1) + e.IMK) * 16 + e.lee(e.IMP))
                    e.pon('IJNB', e.IJNB + 1)
                self._bucle('IMK', e.lee(e.IMQ), ancho)
            # la norma permite 10 bloques; aquí caben 8 y los de otra más
            def pone():
                e.si(ex(MAX_BLOQUES - 16) < e.IJNB,
                     lambda: (e.pon('IMERR', 1), e.pon('IMFIN', 1)),
                     lambda: self._bucle('IMJ', e.lee(e.IMQ + 1), alto))
            if solo:
                e.si(e.lee(e.IMP + 5), pone)
            else:
                pone()
        self._bucle('IMI', e.IJNC, bloques)

    def _olvida(self, tabla):
        """Nada mirado todavía en la tabla"""
        e = self.e
        self._bucle('IMK', HUF12, lambda: e.escribe(tabla + HUF12 + e.IMK, 0))

    def _reinicia_entropia(self):
        e = self.e
        e.pon('IJV', 0)
        e.pon('IJS', 1 << 63)
        for c in range(4):
            e.escribe(self.JC + c * 8 + 6, PRED)
        e.pon('IJRST', e.IJDRI)
        e.pon('IJEOB', 0)

    # Los bits que vienen están arriba del todo en IJV, y gastar n es multiplicar
    # por 2^n: los gastados se salen de la celda.  IJS = 2^(63 - los que hay).
    def _llena_msb(self):
        """Que haya al menos 32 bits"""
        e = self.e

        def cuatro():
            for k in range(4):
                e.pon('IJP%d' % k, e.lee(e.IMLP + k))
            e.pon('IMC', (e.IJP0 < 255) * (e.IJP1 < 255) * (e.IJP2 < 255)
                  * (e.IJP3 < 255))

            def van():
                e.pon('IMLP', e.IMLP + 4)
                e.pon('IJS', e.IJS // P32)
                e.pon('IJV', (((e.IJP0 * 256 + e.IJP1) * 256 + e.IJP2) * 256
                              + e.IJP3) * (e.IJS * 2) + e.IJV)
            e.si(e.IMC, van, lambda: e.mientras(ex(P31) < e.IJS, octeto))

        def octeto():
            e.pon('IMC', e.lee(e.IMLP))
            e.pon('IJS', e.IJS // 256)

            def ff():
                e.si(igual(e.lee(e.IMLP + 1), 0),
                     lambda: e.pon('IMLP', e.IMLP + 2),
                     lambda: e.pon('IMC', 0))   # marcador: ceros
            e.si(igual(e.IMC, 255), ff, lambda: e.pon('IMLP', e.IMLP + 1))
            e.pon('IJV', e.IMC * (e.IJS * 2) + e.IJV)
        e.si(ex(P31) < e.IJS, cuatro)

    def _simbolo_msb(self, tabla, ceros, valor):
        """Lee un código; ceros() antes si lleva; valor() con IJD/IJPS leídos"""
        e = self.e
        # con 32 ya hay para el código y lo que lleve detrás
        self._llena_msb()
        e.pon('IJE', e.lee(e.IJV // P52 + tabla))
        e.si(igual(e.IJE, 0), lambda: e.pon(
            'IJE', e.lee(e.IJV // P48 + tabla + 2 * HUF12)))
        e.pon('IMP', e.IJE % P17)
        e.pon('IJE', e.IJE // P17)
        e.pon('IJPS', e.IJE % P17)
        e.si(igual(e.IMP, 0), lambda: (
            e.pon('IMP', 65536), e.pon('IJPS', 1)))     # código inexistente
        self._gasta(e.IMP)
        ceros(lambda: e.si(ex(1) < e.IJPS, lambda: (
            self._bits_msb('IJD', e.IJPS), valor())))

    def _gasta(self, p):
        e = self.e
        e.pon('IJV', e.IJV * p)
        e.pon('IJS', e.IJS * p)

    def _bits_msb(self, d, p):
        """d = los log2(p) bits siguientes; hace falta tenerlos cargados"""
        e = self.e
        e.pon(d, e.IJV // P32 * p // P32)
        self._gasta(p)

    def _mirado(self, tabla, mira, cabe, lento):
        """Lo que haya apuntado para los 12 bits que vienen, en IJE; si nada,
        mira() lo deja en IMT con esos bits en IMI, y a la otra vuelta"""
        e = self.e
        e.pon('IJE', e.lee(e.IJV // P52 + tabla + HUF12))

        def nuevo():
            e.pon('IMI', e.IJV // P52)
            e.pon('IMT', 1)
            mira()
            e.escribe(e.IMI + tabla + HUF12, e.IMT)
        e.si(e.IJE < 2, lambda: e.si(e.IJE, lento, nuevo), cabe)

    def _mira_uno(self, tabla, i, van, sesgo, hay, nada):
        """El código que empieza en los 12 bits `i`, de los que ya van log2(van):
        si cabe con lo suyo, hay() con el total en IMJ, los ceros en IMR y el
        valor en IMC, o nada() si no trae valor"""
        e = self.e
        e.pon('IMP', e.lee(i + tabla))
        e.pon('IMU', e.IMP % P17)
        e.pon('IMR', e.IMP // P34)
        e.pon('IMP', e.IMP // P17 % P17)
        e.pon('IMJ', e.IMU * e.IMP * van)

        def valor():
            e.pon('IMC', i * e.IMU % HUF12 * e.IMP // HUF12)
            e.si(e.IMC * 2 < e.IMP,
                 lambda: e.pon('IMC', e.IMC + (sesgo + 1) - e.IMP),
                 lambda: e.pon('IMC', e.IMC + sesgo))
            hay()
        e.si((0 < e.IMU) * (e.IMJ <= HUF12),
             lambda: e.si(ex(1) < e.IMP, valor, nada))

    # Lo apuntado para los coeficientes de un bloque, que salen de dos en dos:
    # 2^bits + 2^16 y 2^24 · dónde van + 2^32 · avance + 2^40 y 2^52 · (valor + 2^11)
    # Si falta alguno, un cero: su sitio está por escribir, o fuera del bloque.
    # En varios barridos el fin puede ser de muchos bloques: esos, de uno en uno.
    def _mira_pareja(self):
        e = self.e
        acaba = 1 - e.IJPRO * (0 < e.IMR)

        def junta(uno, dos):
            e.pon('IMT', (e.IMD * 256 + e.IMQ) * (1 << 24) + e.IMA * 65536 + e.IMK
                  + uno * (1 << 40) + dos * P52)

        def fin():
            """detrás, a lo mejor, el fin del bloque"""
            e.pon('IMB', e.IMC)
            self._mira_uno(e.IJAC, e.IMI * e.IMK % HUF12, e.IMK, 2048,
                           lambda: None, lambda: e.si(
                (1 - igual(e.IMR, 15)) * acaba, lambda: (
                    e.pon('IMK', e.IMJ), e.pon('IMD', e.IMD + FIN_B))))

        def primero():
            e.pon('IMK', e.IMJ)
            e.pon('IMA', e.IMR)
            e.pon('IMN', e.IMC)
            e.pon('IMB', 2048)
            e.pon('IMD', e.IMR + 1)
            e.pon('IMQ', e.IMR + 1)

            def otro():
                e.pon('IMK', e.IMJ)
                e.pon('IMQ', e.IMQ + e.IMR)
                e.pon('IMD', e.IMQ + 1)
                fin()

            def ninguno():
                e.si(igual(e.IMR, 15), lambda: (
                    e.pon('IMK', e.IMJ), e.pon('IMD', e.IMD + 16)),
                    lambda: e.si(acaba, lambda: (
                        e.pon('IMK', e.IMJ), e.pon('IMD', e.IMD + FIN_B))))
            self._mira_uno(e.IJAC, e.IMI * e.IMK % HUF12, e.IMK, 2048,
                           otro, ninguno)
            junta(e.IMN, e.IMB)

        def vacio():
            e.pon('IMK', e.IMJ)
            e.pon('IMA', 0)
            e.pon('IMQ', 1)
            e.si(igual(e.IMR, 15), lambda: e.pon('IMD', 16),
                 lambda: e.pon('IMD', FIN_B))
            junta(ex(2048), ex(2048))
        self._mira_uno(e.IJAC, e.IMI, 1, 2048, primero, lambda: e.si(
            igual(e.IMR, 15) + acaba, vacio))

    def _reinicio(self):
        """Marcador de reinicio: a cero, y a por el siguiente"""
        e = self.e
        self._reinicia_entropia()
        # busca el marcador; otro que no sea RST se queda para después
        e.pon('IMA', 1)

        def busca():
            e.pon('IMC', e.lee(e.IMLP + 1))
            e.si(igual(e.lee(e.IMLP), 255) * (0 < e.IMC)
                 * (e.IMC < 255), lambda: (
                e.pon('IMA', 0),
                e.si((ex(207) < e.IMC) * (e.IMC < 216),
                     lambda: e.pon('IMLP', e.IMLP + 2))),
                 lambda: e.pon('IMLP', e.IMLP + 1))
        e.mientras(e.IMA * (e.IMLP < e.IMTOPE), busca)

    # --- JPEG en varios barridos ---
    def _coef(self, k):
        """IMU: celda del coeficiente `k` (en zigzag); IMP: su carril"""
        e = self.e
        e.pon('IMU', k // 4 + e.IJPP)
        e.pon('IMP', e.lee(k % 4 + self.CAR))

    def _pon_coef(self, v):
        e = self.e
        e.pon('IMT', e.lee(e.IMU))
        e.escribe(e.IMU, e.IMT - e.IMT // e.IMP % 65536 * e.IMP
                  + v % 65536 * e.IMP)

    def _barrido(self):
        """Mete en los coeficientes lo que traiga el barrido en curso"""
        e = self.e

        def bloque():
            e.pon('IMQ', e.IJB * 4 + self.BL)
            e.pon('IJCI', e.lee(e.IMQ))
            e.pon('IMJ', e.IJCI - self.JC + self.JX)
            e.pon('IJPP', e.lee(e.IMJ + 6) * e.IJMC + e.lee(e.IMJ + 7) * e.IJMY
                  + e.lee(e.IMQ + 3))
            e.pon('IJAC', e.lee(e.IJCI + 4))
            e.pon('IJKK', e.IJSS)
            e.si(igual(e.IJSS, 0), dc)
            e.si(e.IJAH, afina, ac)
            e.pon('IJB', e.IJB + 1)
            e.si(e.IJNB <= e.IJB, mcu)

        def dc():
            e.pon('IJKK', 1)
            e.pon('IJDC', e.lee(e.IJCI + 3))

            def primero():
                e.pon('IJACC', e.lee(e.IJCI + 6))
                self._simbolo_msb(e.IJDC, lambda f: f(), lambda: e.si(
                    e.IJD * 2 < e.IJPS,
                    lambda: e.pon('IJACC', e.IJACC + e.IJD + 1 - e.IJPS),
                    lambda: e.pon('IJACC', e.IJACC + e.IJD)))
                e.si((e.IJACC < PRED - 65536) + (ex(PRED + 65536) < e.IJACC),
                     lambda: e.pon('IJACC', PRED))
                e.escribe(e.IJCI + 6, e.IJACC)
                e.pon('IMU', e.IJPP)
                e.pon('IMP', 1)
                self._pon_coef(e.IJACC * e.IJAL + (1 << 40) + 32768
                               - PRED * e.IJAL)

            def otro_bit():
                self._llena_msb()
                self._bits_msb('IJD', 2)
                e.si(e.IJD, lambda: e.escribe(
                    e.IJPP, e.lee(e.IJPP) + e.IJAL))
            e.si(e.IJAH, otro_bit, primero)

        def tanda():
            """Fin de banda: este bloque y los que diga"""
            self._llena_msb()
            e.pon('IMK', e.lee(e.IMR + self.POT))
            self._bits_msb('IJEOB', e.IMK)
            e.pon('IJEOB', e.IJEOB + e.IMK)

        def ac():
            def uno():
                def ceros(sigue):
                    e.pon('IMR', e.IJE // P17)
                    sigue()
                    e.si(e.IJPS < 2, lambda: e.si(
                        igual(e.IMR, 15), lambda: e.pon('IJKK', e.IJKK + 16),
                        tanda))

                def valor():
                    e.pon('IJKK', e.IJKK + e.IMR)

                    def guarda():
                        self._coef(e.IJKK)
                        e.si(e.IJD * 2 < e.IJPS, lambda: self._pon_coef(
                            (1 << 40) + 32768 + e.IJD * e.IJAL
                            - (e.IJPS - 1) * e.IJAL),
                            lambda: self._pon_coef(e.IJD * e.IJAL + 32768))
                    e.si(e.IJKK <= e.IJSE, guarda)
                    e.pon('IJKK', e.IJKK + 1)
                self._simbolo_msb(e.IJAC, ceros, valor)

            def pone(donde, v):
                # en su sitio aún hay un cero: basta con sumar
                e.pon('IMJ', donde % 256 + e.IJKK)
                e.pon('IMU', e.IMJ // 4 + e.IJPP)
                e.pon('IMP', e.lee(e.IMJ % 4 + self.CAR) * e.IJAL)
                e.escribe(e.IMU, e.lee(e.IMU) + v * e.IMP - e.IMP * 2048)

            def cabe():
                e.pon('IMP', e.IJE % 65536)
                self._gasta(e.IMP)
                pone(e.IJE // 65536, e.IJE // (1 << 40) % 4096)
                pone(e.IJE // (1 << 24), e.IJE // P52)
                e.pon('IJKK', e.IJE // P32 % 256 + e.IJKK)

            def vuelta():
                self._llena_msb()
                # los dos a la vez si no pasan del final de la banda
                self._mirado(e.IJAC, self._mira_pareja, lambda: e.si(
                    e.IJE // P32 % FIN_B + e.IJKK <= e.IJSE, cabe, uno), uno)
            e.mientras(igual(e.IJEOB, 0) * (e.IJKK <= e.IJSE), vuelta)
            e.si(e.IJEOB, lambda: e.pon('IJEOB', e.IJEOB - 1))

        def recorre():
            """Afina los que ya no son cero; con IMR ceros saltados pone en el
            siguiente IJBC, si trae algo.  IMR = 64: hasta el final"""
            def carril(c):
                def suyo():
                    e.pon('IMK', e.IMT // (1 << 16 * c) % 65536)

                    def cero():
                        def aqui():
                            e.si(e.IJBC, lambda: e.pon(
                                'IMT', e.IMT - 32768 * (1 << 16 * c)
                                + e.IJBC * (1 << 16 * c)))
                            e.pon('IMA', 0)
                        e.si(e.IMR, lambda: e.pon('IMR', e.IMR - 1), aqui)

                    def afinado():
                        self._bits_msb('IJD', 2)
                        e.si(e.IJD, lambda: e.si(
                            e.IMK < 32768,
                            lambda: e.pon('IMT', e.IMT - e.IJAL * (1 << 16 * c)),
                            lambda: e.pon('IMT', e.IMT + e.IJAL * (1 << 16 * c))))
                    e.si(igual(e.IMK, 32768), cero, afinado)
                    e.pon('IJKK', e.IJKK + 1)
                e.si(igual(e.IJKK % 4, c) * e.IMA * (e.IJKK <= e.IJSE), suyo)

            def celda():
                e.pon('IMU', e.IJKK // 4 + e.IJPP)
                e.pon('IMT', e.lee(e.IMU))

                def suelta():
                    self._llena_msb()
                    for c in range(4):
                        carril(c)
                    e.escribe(e.IMU, e.IMT)
                # cuatro ceros que solo hay que pasar
                e.si(igual(e.IMT, CERO4) * igual(e.IJKK % 4, 0) * (ex(3) < e.IMR),
                     lambda: (e.pon('IJKK', e.IJKK + 4),
                              e.pon('IMR', e.IMR - 4)), suelta)
            e.pon('IMA', 1)
            e.mientras(e.IMA * (e.IJKK <= e.IJSE), celda)

        def afina():
            # la vuelta es: símbolo si no hay tanda, y recorrer
            e.pon('IMI', 1)

            def vuelta():
                e.pon('IJBC', 0)
                e.pon('IMR', 64)

                def simbolo():
                    def ceros(sigue):
                        e.pon('IMR', e.IJE // P17)
                        sigue()
                        e.si(e.IJPS < 2, lambda: e.si(
                            igual(e.IMR, 15), lambda: None,
                            lambda: (tanda(), e.pon('IMR', 64))))
                    self._simbolo_msb(e.IJAC, ceros, lambda: e.si(
                        e.IJD * 2 < e.IJPS,
                        lambda: e.pon('IJBC', 32768 - e.IJAL),
                        lambda: e.pon('IJBC', 32768 + e.IJAL)))
                e.si(igual(e.IJEOB, 0), simbolo)
                recorre()
                e.pon('IMI', igual(e.IJEOB, 0) * (e.IJKK <= e.IJSE))
            e.si(e.IJKK <= e.IJSE, lambda: e.mientras(e.IMI, vuelta))
            e.si(e.IJEOB, lambda: e.pon('IJEOB', e.IJEOB - 1))

        def mcu():
            e.pon('IJB', 0)
            e.pon('IJMC', e.IJMC + 1)

            def fila():
                e.pon('IJMC', 0)
                e.pon('IJMY', e.IJMY + 1)
                e.pon('IJSC', e.IJMY < e.IJY)
            e.si(e.IJX <= e.IJMC, fila)

            def cuenta():
                e.pon('IJRST', e.IJRST - 1)
                e.si(igual(e.IJRST, 0), self._reinicio)
            e.si(e.IJDRI * e.IJSC, cuenta)
        e.mientras((e.IMLP < e.IMTOPE) * e.IJSC, bloque)

    def _empieza_salida(self):
        """Con todos los coeficientes, `_entropia` los toma de ahí"""
        e = self.e
        e.pon('IJCOE', 2)
        e.pon('IMFIN', 0)
        self._lista_bloques(0)
        for n in ('IJMC', 'IJB', 'IJLINS', 'IJLIN', 'IJDRI', 'IJMY'):
            e.pon(n, 0)
        e.pon('IJSC', 1)
        e.pon('IJAL', 1)
        # ya no se lee nada: que haya siempre algo delante
        e.pon('IMLP', self.FUE)
        e.pon('IMTOPE', self.FUE + 1)

    def _de_coeficientes(self):
        """IJACC y COEF del bloque que toca"""
        e = self.e
        e.pon('IMJ', e.IJCI - self.JC + self.JX)
        e.pon('IMU', e.lee(e.IMJ + 6) * e.IJMC + e.lee(e.IMJ + 7) * e.IJMY
              + e.lee(e.IMQ + 3))
        e.pon('IJACC', e.lee(e.IMU) % 65536 + PRED - 32768)
        e.pon('IJKK', 0)

        def celda():
            e.pon('IMC', e.lee(e.IMU))

            def carril():
                e.pon('IMT', e.IMC % 65536)
                e.pon('IMC', e.IMC // 65536)

                def algo():
                    e.pon('IMK', e.lee(e.IJQ + e.IJKK))
                    e.pon('IMJ', e.IJKK + self.COEF)

                    def topa(m):
                        e.pon('IMR', m * e.IMK)
                        e.si(ex(COTA) < e.IMR, lambda: e.pon('IMR', COTA))
                    e.si(e.IMT < 32768, lambda: (
                        topa(32768 - e.IMT), e.escribe(e.IMJ, COTA - e.IMR)),
                        lambda: (topa(e.IMT - 32768),
                                 e.escribe(e.IMJ, e.IMR + COTA)))
                    e.pon('IJNAC', e.IJKK)
                e.si((1 - igual(e.IMT, 32768)) * e.IJKK, algo)
                e.pon('IJKK', e.IJKK + 1)
            e.si(igual(e.IMC, CERO4), lambda: e.pon('IJKK', e.IJKK + 4),
                 lambda: self._bucle('IMI', 4, carril))
            e.pon('IMU', e.IMU + 1)
        e.si(1 - igual(e.IJB8, 1), lambda: e.mientras(e.IJKK < 64, celda))

    def _entropia(self):
        """Decodifica bloques hasta completar una fila de MCU o gastar lo leído"""
        e = self.e

        def bloque():
            e.pon('IMQ', e.IJB * 4 + self.BL)
            e.pon('IJCI', e.lee(e.IMQ))
            e.pon('IJPP', e.lee(e.IMQ + 2) * e.IJMC + e.lee(e.IMQ + 1))
            e.pon('IJDC', e.lee(e.IJCI + 3))
            e.pon('IJAC', e.lee(e.IJCI + 4))
            e.pon('IJQ', e.lee(e.IJCI + 2))
            e.pon('IJNAC', 0)
            e.si(igual(e.IJCOE, 2), self._de_coeficientes, codificado)
            e.si(igual(e.IJB8, 1), solo_dc, lambda: e.si(
                e.IJNAC, entero, liso))
            e.pon('IJB', e.IJB + 1)
            e.si(e.IJNB <= e.IJB, mcu)

        def codificado():
            e.pon('IJACC', e.lee(e.IJCI + 6))
            self._llena_msb()
            e.pon('IMA', 1)

            def mira():
                # 2^bits + 2^16 · (diferencia + 2^15)
                self._mira_uno(e.IJDC, e.IMI, 1, 32768, lambda: e.pon(
                    'IMT', e.IMC * 65536 + e.IMJ), lambda: e.pon(
                    'IMT', ex(32768 * 65536) + e.IMJ))

            def cabe():
                e.pon('IMP', e.IJE % 65536)
                self._gasta(e.IMP)
                e.pon('IJACC', e.IJACC + e.IJE // 65536 - 32768)
                e.pon('IMA', 0)

            def lento():
                self._simbolo_msb(e.IJDC, lambda f: f(), lambda: e.si(
                    e.IJD * 2 < e.IJPS,
                    lambda: e.pon('IJACC', e.IJACC + e.IJD + 1 - e.IJPS),
                    lambda: e.pon('IJACC', e.IJACC + e.IJD)))
                e.pon('IMA', 0)
            e.mientras(e.IMA, lambda: self._mirado(e.IJDC, mira, cabe, lento))
            # datos rotos: que no se salga del sesgo
            e.si((e.IJACC < PRED - 65536) + (ex(PRED + 65536) < e.IJACC),
                 lambda: e.pon('IJACC', PRED))
            e.escribe(e.IJCI + 6, e.IJACC)
            e.si(e.IJPRO, lambda: None, ac)

        def ac():
            e.pon('IJKK', 1)

            def topa(m):
                e.pon('IMU', m * e.IMT)
                e.si(ex(COTA) < e.IMU, lambda: e.pon('IMU', COTA))

            def uno():
                def ceros(sigue):
                    e.pon('IMR', e.IJE // P17)

                    def nada():
                        # ZRL salta 16; lo demás es fin de bloque
                        e.si(igual(e.IMR, 15), lambda: e.pon('IJKK', e.IJKK + 16),
                             lambda: e.pon('IJKK', e.IJKK + FIN_B))
                    sigue()
                    e.si(e.IJPS < 2, nada)

                def valor():
                    e.pon('IJKK', e.IJKK + e.IMR)
                    e.pon('IMT', e.lee(e.IJQ + e.IJKK))
                    e.pon('IMJ', e.IJKK + self.COEF)
                    e.si(e.IJD * 2 < e.IJPS, lambda: (
                        topa(e.IJPS - 1 - e.IJD),
                        e.escribe(e.IMJ, COTA - e.IMU)), lambda: (
                        topa(e.IJD), e.escribe(e.IMJ, e.IMU + COTA)))
                    e.pon('IJKK', e.IJKK + 1)
                self._simbolo_msb(e.IJAC, ceros, valor)

            def pone(donde, v):
                # el valor va con sesgo UNO_K hasta que se topa
                e.pon('IMJ', donde % 256 + e.IJKK)
                e.pon('IMT', e.lee(e.IJQ + e.IMJ))
                e.pon('IMU', v * e.IMT + UNO_K - e.IMT * 2048)
                e.si(e.IMU < UNO_K - COTA, lambda: e.pon('IMU', UNO_K - COTA))
                e.si(ex(UNO_K + COTA) < e.IMU,
                     lambda: e.pon('IMU', UNO_K + COTA))
                e.escribe(e.IMJ + self.COEF, e.IMU - (UNO_K - COTA))

            def cabe(escribe):
                def f():
                    e.pon('IMP', e.IJE % 65536)
                    self._gasta(e.IMP)
                    if escribe:
                        pone(e.IJE // 65536, e.IJE // (1 << 40) % 4096)
                        pone(e.IJE // (1 << 24), e.IJE // P52)
                    e.pon('IJKK', e.IJE // P32 % 256 + e.IJKK)
                return f

            def todos(escribe):
                # si con eso se llega al final del bloque, de uno en uno: lo de
                # detrás del último ya no es suyo
                def f(si_no=None):
                    e.si(e.IJE // P32 % FIN_B + e.IJKK < 64, cabe(escribe), si_no)

                def vuelta():
                    self._llena_msb()
                    self._mirado(e.IJAC, self._mira_pareja, lambda: f(uno), uno)

                    def otra():
                        # con los 32 bits de antes hay para dos
                        e.pon('IJE', e.lee(e.IJV // P52 + e.IJAC + HUF12))
                        e.si(ex(1) < e.IJE, f)
                    e.si((e.IJKK < 64) * (e.IJS <= 1 << 51), otra)
                return lambda: e.mientras(e.IJKK < 64, vuelta)
            # con la media basta: los demás, solo pasarlos
            e.si(igual(e.IJB8, 1), todos(False), todos(True))
            # el último que no es cero: si acaba con un fin, el de antes
            e.si(e.IJKK < FIN_B, lambda: e.pon('IJNAC', 63),
                 lambda: e.pon('IJNAC', e.IJKK - (FIN_B + 1)))

        def media():
            """IJD = media del bloque, 0..255"""
            e.pon('IMT', e.lee(e.IJQ) * e.IJAL)
            e.pon('IMU', PRED * e.IMT)
            e.pon('IMT', e.IJACC * e.IMT + 128 * 8 + 4)
            e.si(e.IMT < e.IMU, lambda: e.pon('IJD', 0), lambda: (
                e.pon('IJD', (e.IMT - e.IMU) // 8),
                e.si(ex(255) < e.IJD, lambda: e.pon('IJD', 255))))

        def solo_dc():
            media()
            e.escribe(e.IJPP, e.IJD)

        def liso():
            media()
            e.pon('IJST', e.lee(e.IJCI + 7))

            def llano(n):
                def f():
                    for y in range(n):
                        for x in range(n):
                            e.escribe(e.IJPP + x, e.IJD)
                        e.pon('IJPP', e.IJPP + e.IJST)
                return f
            tamano(llano)

        def tamano(cual):
            e.pon('IMK', e.lee(e.IJCI - self.JC + self.JE + 2))
            def prueba(ns):
                if not ns[1:]:
                    return cual(ns[0])
                return lambda: e.si(igual(e.IMK, ns[0]), cual(ns[0]),
                                    prueba(ns[1:]))
            prueba((8,) + ESCALAS)()

        def entero():
            e.pon('IMT', e.lee(e.IJQ))
            e.pon('IMU', PRED * e.IMT)
            e.pon('IMT', e.IJACC * e.IMT + COTA)
            e.si(e.IMT < e.IMU, lambda: e.pon('IMT', 0),
                 lambda: e.pon('IMT', e.IMT - e.IMU))
            e.si(ex(2 * COTA) < e.IMT, lambda: e.pon('IMT', 2 * COTA))
            e.escribe(self.COEF, e.IMT)
            e.pon('IJST', e.lee(e.IJCI + 7))
            tamano(lambda n: lambda: corta(n, CORTES))

        def corta(n, cortes):
            # según hasta dónde llegan en zigzag, faltan diagonales enteras
            e.si(e.IJNAC <= cortes[0], lambda: self._idct(n, cortes[0]),
                 lambda: corta(n, cortes[1:]) if cortes[2:]
                 else self._idct(n, cortes[1]))

        def mcu():
            e.pon('IJB', 0)
            e.pon('IJMC', e.IJMC + 1)

            def fila():
                e.pon('IJMC', 0)
                e.pon('IJMY', e.IJMY + 1)
                e.pon('IJLIN', 0)
                e.pon('IJLINS', e.IJVM * e.IJB8)
                e.pon('IJMF', e.IJMF - 1)
            e.si(e.IJMX <= e.IJMC, fila)

            def cuenta():
                e.pon('IJRST', e.IJRST - 1)
                e.si(igual(e.IJRST, 0), self._reinicio)
            e.si(e.IJDRI, cuenta)

        e.mientras((e.IMLP < e.IMTOPE) * (e.IJLINS <= e.IJLIN)
                   * (0 < e.IJMF), bloque)
        # última fila de MCU: con sacarla se acaba
        e.si(igual(e.IJMF, 0) * (e.IJLINS <= e.IJLIN),
             lambda: e.pon('IMFIN', 1))

    def _idct(self, n, corte):
        """Transformada inversa de COEF (en zigzag, con sesgo COTA) al plano en
        IJPP, a `n` muestras de lado; pasado el coeficiente `corte` todos son cero

        Suma directa con los cosenos en 1/2048 y sin redondeos por el camino,
        sacando factor común donde los signos se repiten.  Cada valor lleva un
        sesgo que se conoce al emitir.  Las columnas van de dos en dos, cada una
        en media celda.  Con menos de 8 muestras, cada una es la media exacta de
        las que le tocan.

        Un valor es (celda, sesgos, magnitudes), con un sesgo y una magnitud
        por carril.
        """
        import math
        e = self.e

        def toca(x, X):
            # lo que la muestra x de ocho pone en la X de n
            return max(0, min((x + 1) * n, (X + 1) * 8) - max(x * n, X * 8)) / 8
        peso = [[2048 if not u else round(2048 * math.sqrt(2) * sum(
            math.cos((2 * x + 1) * u * math.pi / 16) * toca(x, X)
            for x in range(8))) for u in range(8)]
            for X in range((n + 1) // 2)]
        usa = [u for u in range(8) if any(p[u] for p in peso)]
        hay = {z: k for k, z in enumerate(ZIGZAG[:corte + 1])}

        def combina(dst, terminos):
            """dst = suma de k*v + sesgo, sin bajar de cero en ningún carril"""
            terminos = [(k, v) for k, v in terminos if any(v[2])]
            pos = [(k, v) for k, v in terminos if k > 0]
            neg = [(-k, v) for k, v in terminos if k < 0]
            car = range(max([len(v[1]) for _, v in terminos] or [1]))
            extra = [max(0, sum(k * (v[1][c] + v[2][c]) for k, v in neg)
                         - sum(k * (v[1][c] - v[2][c]) for k, v in pos))
                     for c in car]
            ses = [extra[c] + sum(k * v[1][c] for k, v in pos)
                   - sum(k * v[1][c] for k, v in neg) for c in car]
            mag = [sum(abs(k) * v[2][c] for k, v in terminos) for c in car]
            for c in car:
                tope = extra[c] + sum(k * (v[1][c] + v[2][c]) for k, v in pos)
                assert ses[c] >= mag[c] and tope < (P32 if len(car) > 1 else 1 << 63)
            x = ex(sum(v << 32 * c for c, v in enumerate(extra)))
            for k, v in pos:
                x = v[0] * k + x if k != 1 else v[0] + x
            for k, v in neg:
                x = x - v[0] * k if k != 1 else x - v[0]
            e.pon(dst, x)
            return getattr(e, dst), ses, mag

        def una(x, salida):
            """x: coeficientes; salida(n, a, b, signo) recibe parte par e impar"""
            def parte(nombre, X, cuales):
                return combina(nombre, [(peso[X][k], x[k]) for k in cuales
                                        if k in x and peso[X][k]])
            m = n // 2
            u = [parte('IJW%d' % (4 + X), X, (1, 3, 5, 7)) for X in range(m)]
            if n % 2 or m == 1:
                # la de en medio, si la hay, solo tiene parte par
                t = [parte('IJW%d' % X, X, (0, 2, 4, 6))
                     for X in range((n + 1) // 2)]
                if n % 2:
                    salida(m, t[m], None, 1)
            else:
                # la par, otra vez en dos
                t = [None] * m
                if m % 2:
                    t[m // 2] = parte('IJW%d' % (m // 2), m // 2, (0, 2, 4, 6))
                for X in range(m // 2):
                    a = parte('IMT', X, (0, 4))
                    if 2 not in x and 6 not in x:
                        t[X] = t[m - 1 - X] = combina('IJW%d' % X, [(1, a)])
                        continue
                    b = parte('IMU', X, (2, 6))
                    t[X] = combina('IJW%d' % X, [(1, a), (1, b)])
                    t[m - 1 - X] = combina('IJW%d' % (m - 1 - X),
                                           [(1, a), (-1, b)])
            for X in range(m):
                salida(X, t[X], u[X], 1)
                salida(n - 1 - X, t[X], u[X], -1)
        medio = {}
        # columnas
        for x in range(0, 8, 2):
            ent = {}
            for k in usa:
                d = [c for c in (0, 1) if x + c in usa and k * 8 + x + c in hay]
                if d:
                    v = [e.lee(self.COEF + hay[k * 8 + x + c]) * (P32 if c else 1)
                         for c in d]
                    e.pon('IJT%d' % (k * 8 + x), v[0] + v[1] if v[1:] else v[0])
                    s = [COTA if c in d else 0 for c in (0, 1)]
                    ent[k] = getattr(e, 'IJT%d' % (k * 8 + x)), s, s
            if not ent:
                continue
            van = [c for c in (0, 1) if any(v[1][c] for v in ent.values())]

            def sal(y, t, u, s, x=x, van=van):
                v = combina('IMT', [(1, t)] + ([(s, u)] if u else []))
                if van == [0]:
                    e.pon('IJT%d' % (y * 8 + x), v[0])
                elif van == [1]:
                    e.pon('IJT%d' % (y * 8 + x + 1), v[0] // P32)
                else:
                    e.pon('IJT%d' % (y * 8 + x), v[0] % P32)
                    e.pon('IJT%d' % (y * 8 + x + 1), v[0] // P32)
                for c in van:
                    medio[y * 8 + x + c] = (getattr(e, 'IJT%d' % (y * 8 + x + c)),
                                            [v[1][c]], [v[2][c]])
            una(ent, sal)
        for k in range(corte + 1):
            e.escribe(self.COEF + k, COTA)
        # filas
        for y in range(n):
            def sal(x, t, u, s):
                v = combina('IMT', [(1, t)] + ([(s, u)] if u else []))
                # escala total 2^22 * 8; +128 y redondeo
                esc = 1 << 25
                sesgo = -(-v[1][0] // esc) * esc
                suma = sesgo - v[1][0] + 128 * esc + esc // 2
                e.pon('IMT', (v[0] + suma) // esc)
                o = sesgo // esc
                e.si(e.IMT < o, lambda: e.pon('IMT', 0),
                     lambda: e.pon('IMT', e.IMT - o))
                e.si(ex(255) < e.IMT, lambda: e.pon('IMT', 255))
                e.escribe(e.IJPP + x, e.IMT)
            una({k: medio[y * 8 + k] for k in usa if y * 8 + k in medio}, sal)
            e.pon('IJPP', e.IJPP + e.IJST)

    def _linea_jpeg(self):
        """Pasa la siguiente línea de los planos, entrelazada, a LINEA"""
        e = self.e

        def comp():
            e.pon('IMQ', e.IMI * 8 + self.JC)
            e.pon('IMU', e.IMI * 8 + self.JE)
            e.pon('IMB', e.lee(e.IMU))
            e.pon('IMP', e.IJLIN * e.lee(e.IMU + 1) // e.IJVM
                  * e.lee(e.IMQ + 7) + e.lee(e.IMQ + 5))
            e.pon('IMJ', e.IMI + self.LINEA)
            e.pon('IMK', e.IMW)

            def igualado():
                e.mientras(e.IMK, lambda: (
                    e.escribe(e.IMJ, e.lee(e.IMP)),
                    e.pon('IMP', e.IMP + 1), e.pon('IMJ', e.IMJ + e.IJNC),
                    e.pon('IMK', e.IMK - 1)))

            def repetido():
                e.pon('IMA', 0)
                e.mientras(e.IMK, lambda: (
                    e.escribe(e.IMJ, e.lee(e.IMP)),
                    e.pon('IMJ', e.IMJ + e.IJNC),
                    e.pon('IMK', e.IMK - 1),
                    e.pon('IMA', e.IMA + e.IMB),
                    e.si(e.IJHM <= e.IMA, lambda: (
                        e.pon('IMA', e.IMA - e.IJHM),
                        e.pon('IMP', e.IMP + 1)))))
            e.si(igual(e.IMB, e.IJHM), igualado, repetido)
        self._bucle('IMI', e.IJNC, comp)
        e.pon('IJLIN', e.IJLIN + 1)
        e.pon('IMRP', self.LINEA)
        e.pon('IMVP', e.IMROWL + self.LINEA)

    # --- del JPEG al almacén, sin filas de por medio ---
    # Lo normal al sacarlo a su escala: a cada muestra le toca una celda.  Vale con
    # gris, luma y croma (enteras o con la croma a la mitad de ancho) y tintas.
    def _mira_directa(self):
        """IJPL = 1 si se puede, con sus tablas hechas; 2, croma a la mitad"""
        e = self.e

        def ancho(k):
            return e.lee(self.JE + 8 * k)
        lleno = igual(ancho(0), e.IJHM)

        def gris():
            # el color de cada valor, ya como va en el almacén
            e.pon('IJPL', 1)
            self._bucle('IMI', 256, lambda: (
                e.pon('IMT', e.lee(e.IMI + self.CT)),
                e.escribe(e.IMI + (self.CT + 256), (
                    (e.IMT // S2 + 255 * 4096) * 4096 + e.IMT // S1 % S1) * 4096
                    + e.IMT % S1)))

        def limites():
            self._bucle('IMI', 768, lambda: (
                e.si(e.IMI < 256, lambda: e.pon('IMT', 0), lambda: e.si(
                    e.IMI < 512, lambda: e.pon('IMT', e.IMI - 256),
                    lambda: e.pon('IMT', 255))),
                e.escribe(e.IMI + self.CT, e.IMT)))

        def color():
            e.pon('IJPL', lleno * igual(ancho(1), ancho(2))
                  * (igual(ancho(1), e.IJHM)
                     + igual(ancho(1) * 2, e.IJHM) * 2))
            e.si(e.IJPL, limites)

        def cuatro():
            e.pon('IJPL', lleno * igual(ancho(1), e.IJHM)
                  * igual(ancho(2), e.IJHM) * igual(ancho(3), e.IJHM))
        e.si(igual(e.IMNC, 1), gris)
        e.si(igual(e.IMNC, 3) * e.IMYCC * (1 - (0 < e.IMDEN))
             * (1 - (0 < e.IMPF)), color)
        e.si(igual(e.IMNC, 4), cuatro)

    def _linea_directa(self):
        e = self.e
        for k in range(4):
            q, u = self.JC + 8 * k, self.JE + 8 * k
            e.si(ex(k) < e.IJNC, lambda k=k, q=q, u=u: e.pon(
                'IJP%d' % k, e.IJLIN * e.lee(ex(u + 1)) // e.IJVM
                * e.lee(ex(q + 7)) + e.lee(ex(q + 5))))
        e.pon('IMK', e.IMW)

        def gris():
            e.mientras(e.IMK, lambda: (
                e.escribe(e.IMOP, e.lee(e.lee(e.IJP0) + (self.CT + 256))),
                e.pon('IJP0', e.IJP0 + 1), e.pon('IMOP', e.IMOP + 1),
                e.pon('IMK', e.IMK - 1)))

        def croma():
            """Lo que suma a la luma cada canal, con el centro de la tabla"""
            e.pon('IMU', e.lee(e.IJP1))
            e.pon('IMT', e.lee(e.IJP2))
            c0 = 256 * 65536 + 32768
            e.pon('IMCR', (e.IMT * 91881 + (c0 - 128 * 91881)) // 65536 + self.CT)
            e.pon('IMCG', (ex(c0 + 128 * (22554 + 46802)) - e.IMU * 22554
                           - e.IMT * 46802) // 65536 + self.CT)
            e.pon('IMCB', (e.IMU * 116130 + (c0 - 128 * 116130)) // 65536
                  + self.CT)
            e.pon('IJP1', e.IJP1 + 1)
            e.pon('IJP2', e.IJP2 + 1)

        def pixel(k):
            e.pon('IMT', e.lee(e.IJP0 + k))
            e.escribe(e.IMOP + k, (
                (e.lee(e.IMT + e.IMCB) + 255 * 4096) * 4096
                + e.lee(e.IMT + e.IMCG)) * 4096 + e.lee(e.IMT + e.IMCR))

        def avanza(n):
            e.pon('IJP0', e.IJP0 + n)
            e.pon('IMOP', e.IMOP + n)
            e.pon('IMK', e.IMK - n)

        def entera():
            e.mientras(e.IMK, lambda: (croma(), pixel(0), avanza(1)))

        def mitad():
            e.mientras(ex(1) < e.IMK, lambda: (
                croma(), pixel(0), pixel(1), avanza(2)))
            entera()

        def cuatro():
            def uno():
                for k, c in enumerate(('IMCR', 'IMCG', 'IMCB', 'IMCK')):
                    e.pon(c, e.lee(getattr(e, 'IJP%d' % k)))
                    e.pon('IJP%d' % k, getattr(e, 'IJP%d' % k) + 1)
                self._tintas_o_igual()
                e.escribe(e.IMOP, e.IMK + 255 * P36)
                e.pon('IMOP', e.IMOP + 1)
                e.pon('IMI', e.IMI - 1)
            e.pon('IMI', e.IMW)
            e.pon('IMP', P32)
            e.mientras(e.IMI, uno)
        e.si(igual(e.IJNC, 1), gris)
        e.si(igual(e.IJNC, 3), lambda: e.si(ex(1) < e.IJPL, mitad, entera))
        e.si(igual(e.IJNC, 4), cuatro)
        e.pon('IJLIN', e.IJLIN + 1)
        e.pon('IMFILY', e.IMFILY + 1)
        e.si(e.IMH <= e.IMFILY, lambda: (
            e.pon('IMFIN', 1), e.pon('IJLINS', 0), e.pon('IMN', 0)))
        # no queda ninguna fila por consumir
        e.pon('IMRP', self.LINEA)
        e.pon('IMVP', self.LINEA)

    def _coef_a_cero(self):
        """COEF en su sesgo, como lo deja cada transformada"""
        self._bucle('IMI', 64, lambda: self.e.escribe(
            self.e.IMI + self.COEF, COTA))

    # --- geometría ---
    def esquinas(self):
        """De (MX,MY)=(0,0), (NX,NY)=(1,0) y (OX,OY)=(0,1) en 1/256 px a los
        cantos (0 arriba a la izquierda, 1 a la derecha, 2 abajo), los lados
        en píxeles, los pasos inversos y la caja."""
        e, B = self.e, self.pin.B
        e.pon('IMHAY', 0)
        e.pon('IMHAYM', 0)
        tope = B // 4
        for k, l in enumerate('MNO'):
            for eje in 'XY':
                s, m = (getattr(e, l + eje + c) for c in 'SM')
                e.si(ex(tope) < m, lambda l=l, eje=eje: e.pon(l + eje + 'M', tope))
                d = 'IM%s%d' % (eje, k)
                e.si(s, lambda d=d, m=m: e.pon(d, B - m),
                     lambda d=d, m=m: e.pon(d, m + B))
        # la primera fila de muestras es la de arriba, (0,1): de ahí se parte
        for eje in 'XY':
            c0, c1, c2 = ('IM%s%d' % (eje, k) for k in range(3))
            e.pon(c1, getattr(e, c1) + getattr(e, c2) - getattr(e, c0))
            e.pon('IMT', getattr(e, c0))
            e.pon(c0, getattr(e, c2))
            e.pon(c2, e.IMT)

        for n in SITIO:             # tal cual, para `_sin_redondeo`
            e.pon('IMO' + n, getattr(e, 'IM' + n))

        def redondea(a, b, c):
            """Cantos rectos a píxeles enteros: las tiras contiguas no dejan
            costura.  `a` y `b` son los extremos; `c` va con `a`"""
            ea, eb = getattr(e, a), getattr(e, b)
            e.pon('IMA', ea < eb)
            e.pon(a, (ea + 128) // 256 * 256)
            e.pon(b, (eb + 128) // 256 * 256)
            # al menos un píxel
            e.si(igual(getattr(e, a), getattr(e, b)), lambda: e.si(
                e.IMA, lambda: e.pon(b, getattr(e, a) + 256),
                lambda: e.pon(a, getattr(e, b) + 256)))
            e.pon(c, getattr(e, a))
        recto = igual(e.IMY0, e.IMY1) * igual(e.IMX0, e.IMX2)
        girado = igual(e.IMX0, e.IMX1) * igual(e.IMY0, e.IMY2)
        e.pon('IMT', recto)
        e.pon('IMU', girado)
        e.si(e.IMT, lambda: (redondea('IMX0', 'IMX1', 'IMX2'),
                             redondea('IMY0', 'IMY2', 'IMY1')),
             lambda: e.si(e.IMU, lambda: (redondea('IMX0', 'IMX2', 'IMX1'),
                                          redondea('IMY0', 'IMY1', 'IMY2'))))
        # lados en píxeles, por arriba
        for d, k in (('IMPXU', 1), ('IMPXV', 2)):
            for a, eje in (('AX', 'X'), ('AY', 'Y')):
                p, q = (getattr(e, 'IM%s%d' % (eje, j)) for j in (0, k))
                e.si(p < q, lambda a=a, p=p, q=q: e.pon(a, q - p),
                     lambda a=a, p=p, q=q: e.pon(a, p - q))
            e.pon('LEN', 0)
            e.si(e.AX + e.AY, self.pin._raiz)
            e.pon(d, (e.LEN + 255) // 256)
            e.si(igual(getattr(e, d), 0), lambda d=d: e.pon(d, 1))

    def _signo(self, s, m, a, b):
        """s, m = signo y magnitud de a - b"""
        e = self.e
        e.pon(s, a < b)
        e.si(getattr(e, s), lambda: e.pon(m, b - a), lambda: e.pon(m, a - b))

    def pinta(self):
        """Compone el almacén (con su máscara) dentro del paralelogramo.

        Necesita ALFA, el recorte y, en las de una tinta, RR RG RB.  Con IMZ, una
        máscara no se pinta: queda en un nivel de recorte libre a partir de
        NIVEL, para que `pintar_pendiente` la rellene con un patrón.
        """
        e, B = self.e, self.pin.B
        self.pin.vuelca()
        self.pin._cambia()
        # muy reducida, cada píxel es la media justa de lo que cae en él, y los
        # cantos van donde tocan
        e.pon('IMCA', (1 - e.IMSOLO) * (e.IMPXU * MUCHO < e.IMW)
              * (e.IMPXV * MUCHO < e.IMH))
        e.si(e.IMCA, lambda: [e.pon('IM' + n, getattr(e, 'IMO' + n)) for n in SITIO])
        e.si(1 - e.IMSOLO, lambda: e.pon('IMZ', 0))
        e.pon('IMZN', 0)
        # columnas de la matriz: dx1 dy1 (u) y dx2 dy2 (v), signo y magnitud
        lados = {}
        for n, k, eje, (s, m) in ((0, 1, 'X', ('MXS', 'MXM')),
                                  (1, 1, 'Y', ('MYS', 'MYM')),
                                  (2, 2, 'X', ('NXS', 'NXM')),
                                  (3, 2, 'Y', ('NYS', 'NYM'))):
            self._signo(s, m, getattr(e, 'IM%s%d' % (eje, k)),
                        getattr(e, 'IM%s0' % eje))
        # det = dx1*dy2 - dx2*dy1
        e.pon('IMA', e.MXM * e.NYM)
        e.pon('IMB', e.NXM * e.MYM)
        e.pon('IMT', (e.MXS + e.NYS) % 2)
        e.pon('IMU', (e.NXS + e.MYS) % 2)

        def restas():
            self._signo('IMDS', 'IMDET', e.IMA, e.IMB)
            e.pon('IMDS', (e.IMDS + e.IMT) % 2)
        e.si(igual(e.IMT, e.IMU), restas, lambda: (
            e.pon('IMDET', e.IMA + e.IMB), e.pon('IMDS', e.IMT)))

        def hay():
            # pasos por píxel de u y v: +-(256 * lado * UNO / det), con sesgo
            for d, (s, m), inv in (('IMUX', ('NYS', 'NYM'), 0),
                                   ('IMUY', ('NXS', 'NXM'), 1),
                                   ('IMVX', ('MYS', 'MYM'), 1),
                                   ('IMVY', ('MXS', 'MXM'), 0)):
                e.pon('IMT', getattr(e, m) * (256 * UNO) // e.IMDET)
                e.si(ex(SESGO_U >> 12) < e.IMT,
                     lambda: e.pon('IMT', SESGO_U >> 12))
                e.pon('IMU', (getattr(e, s) + e.IMDS + inv) % 2)
                e.si(e.IMU, lambda d=d: e.pon(d, SESGO_U - e.IMT),
                     lambda d=d: e.pon(d, SESGO_U + e.IMT))
            # valor en el centro del píxel (0, 0)
            for d, px, py in (('IMU0', 'IMUX', 'IMUY'), ('IMVV0', 'IMVX', 'IMVY')):
                e.pon(d, SESGO_U)
                for p, c in ((px, 'IMX0'), (py, 'IMY0')):
                    self._signo('IMT', 'IMA', ex(B + 128), getattr(e, c))
                    self._signo('IMU', 'IMB', getattr(e, p), ex(SESGO_U))
                    # IMA < 2^23 y IMB < 2^48: por partes para no desbordar
                    e.pon('IMB', e.IMB // 256 * e.IMA
                          + e.IMB % 256 * e.IMA // 256)
                    e.si(ex(SESGO_U >> 3) < e.IMB,
                         lambda: e.pon('IMB', SESGO_U >> 3))
                    e.si(igual(e.IMT, e.IMU),
                         lambda d=d: e.pon(d, getattr(e, d) + e.IMB),
                         lambda d=d: e.pon(d, getattr(e, d) - e.IMB))
            # cuatro muestras por píxel, a un cuarto del centro
            for c, px, py in (('U', 'IMUX', 'IMUY'), ('V', 'IMVX', 'IMVY')):
                for k in range(4):
                    x = getattr(e, px)
                    y = getattr(e, py)
                    # sesgo total SESGO_U / 2
                    a = x // 4 if k % 2 else SESGO_U // 2 - x // 4
                    b = y // 4 if k // 2 else SESGO_U // 2 - y // 4
                    e.pon('IMO%s%d' % (c, k), a + b)
            # el recorte del lector puede ser mayor que el lienzo
            self.pin._min('CX1', e.CX1, e.W)
            self.pin._min('CY1', e.CY1, e.H)
            e.pon('IMRA', (1 - (0 < e.IMZ)) * (1 - e.IMSOLO) * (1 - e.IMHAYM)
                  * (1 - (0 < e.MSK)) * (1 - (e.ALFA < 255))
                  * (1 - (0 < e.MODO)) * (1 - e.TKA)
                  * igual(e.IMUY, SESGO_U) * igual(e.IMVX, SESGO_U)
                  * igual(e.IMX0 % 256, 0) * igual(e.IMX1 % 256, 0)
                  * igual(e.IMY0 % 256, 0) * igual(e.IMY2 % 256, 0)
                  * (1 - e.IMCA))
            e.si(e.IMRA, self._pasa_recta)
            e.si(1 - e.IMRA, lambda: (self._contorno(), self._pasa()))
        e.si(e.IMDET, hay)

    def _a_su_fila(self):
        """IMUU, IMVV: u y v en el píxel (X, Y)"""
        e = self.e
        e.pon('IMYA', e.Y)
        for d, o, px, py in (('IMUU', 'IMU0', 'IMUX', 'IMUY'),
                             ('IMVV', 'IMVV0', 'IMVX', 'IMVY')):
            e.pon(d, getattr(e, o))
            for p, n in ((px, 'X'), (py, 'Y')):
                self._signo('IMU', 'IMB', getattr(e, p), ex(SESGO_U))
                e.pon('IMB', e.IMB * getattr(e, n))
                e.si(ex(SESGO_U >> 3) < e.IMB,
                     lambda: e.pon('IMB', SESGO_U >> 3))
                e.si(e.IMU, lambda d=d: e.pon(d, getattr(e, d) - e.IMB),
                     lambda d=d: e.pon(d, getattr(e, d) + e.IMB))

    def _topa(self, d, s):
        e = self.e
        v = getattr(e, d)
        e.si(v < s, lambda: e.pon(d, 0), lambda: e.pon(d, v - s))
        e.si(ex(UNO - 1) < v, lambda: e.pon(d, UNO - 1))

    def _vecinos(self, t, a, n, i, f):
        """i, f = la muestra de antes de `t` y lo que pesa la siguiente, de 64"""
        e = self.e
        ff = getattr(e, f)
        e.pon(f, getattr(e, t) * getattr(e, a) // (UNO * 4))
        e.si(ff < 32, lambda: e.pon(f, 0), lambda: e.pon(f, ff - 32))
        e.pon(i, ff // 64)
        e.pon(f, ff % 64)
        e.si(getattr(e, n) < getattr(e, i) + 2, lambda: (
            e.pon(f, 0), e.pon(i, getattr(e, n) - 1)))

    def _fila_ampliada(self):
        """IMRC, IMRB: las filas de arriba y de abajo; IMRF lo que pesa esta"""
        e = self.e
        e.pon('IMTV', e.IMVV)
        self._topa('IMTV', SESGO_U)
        self._vecinos('IMTV', 'IMAV', 'IMAH', 'IMJ', 'IMRF')
        e.pon('IMRC', e.IMJ * e.IMAW + e.IMAB)
        e.pon('IMRB', e.IMRC)
        e.si(e.IMRF, lambda: e.pon('IMRB', e.IMRC + e.IMAW))
        e.pon('IMRI', e.IMAW)       # ninguna columna guardada

    def _columna(self, k, i):
        """La columna `i`, ya mezcladas sus dos filas: R B y G A"""
        e = self.e
        e.pon('IMQ', e.lee(e.IMRC + i))
        e.pon('IMU', e.lee(e.IMRB + i))
        for d, x in (('IMRP%d', 1), ('IMRQ%d', 4096)):
            a, b = (v if x == 1 else v // x for v in (e.IMQ, e.IMU))
            a, b = (v // (1 << 24) % 4096 * (1 << 24) + v % 4096
                    for v in (a, b))
            e.pon(d % k, a * (64 - e.IMRF) + b * e.IMRF)

    def _columnas(self):
        """Las dos del píxel, en IMRP y IMRQ, y en IMK lo que pesa la segunda"""
        e = self.e
        e.pon('IMTU', e.IMUU)
        self._topa('IMTU', SESGO_U)
        self._vecinos('IMTU', 'IMAU', 'IMAW', 'IMI', 'IMK')

        def nueva():
            # al avanzar una, la segunda pasa a ser la primera
            e.si(igual(e.IMI, e.IMRI + 1), lambda: (
                e.pon('IMRP0', e.IMRP1), e.pon('IMRQ0', e.IMRQ1)),
                lambda: self._columna(0, e.IMI))
            e.pon('IMRI', e.IMI)
            e.si(e.IMI + 1 < e.IMAW, lambda: self._columna(1, e.IMI + 1))
        e.si(1 - igual(e.IMI, e.IMRI), nueva)

    def _pasa_recta(self):
        """Imagen opaca de lados rectos y en píxeles enteros: por filas, sin
        coberturas.  Da lo mismo que `_pasa`.  Si sale algo que no era opaco, deja
        IMRA a 0 y se repite por allí: lo pintado ya era definitivo."""
        e, pin, B = self.e, self.pin, self.pin.B
        for a, z, p, q, c0, c1 in (('IMRX', 'IMRZ', 'IMX0', 'IMX1', 'CX0', 'CX1'),
                                   ('IMRY', 'IMRW', 'IMY0', 'IMY2', 'CY0', 'CY1')):
            pin._min(a, getattr(e, p) // 256, getattr(e, q) // 256)
            pin._max(z, getattr(e, p) // 256, getattr(e, q) // 256)
            pin._max(a, getattr(e, a), getattr(e, c0) + B // 256)
            pin._min(z, getattr(e, z), getattr(e, c1) + B // 256)
            e.pon(a, getattr(e, a) - B // 256)
            e.si(getattr(e, z) < getattr(e, a) + B // 256,
                 lambda a=a, z=z: e.pon(z, getattr(e, a) + B // 256))
            e.pon(z, getattr(e, z) - B // 256)
        e.pon('IMLIA', (e.IMAW < e.IMPXU + 1) * (e.IMAH < e.IMPXV + 1))

        # con recorte se mezcla en los bordes, y eso no se puede repetir: antes
        # hay que saber que es opaca
        def opaca():
            e.pon('BCL', (e.CLN - 1) * e.NPX + pin.CL)
            e.pon('IMT', 0)
            self._bucle('IMI', e.IMAW * e.IMAH, lambda: e.pon(
                'IMT', e.lee(e.IMI + e.IMAB) // P36 + e.IMT))
            e.pon('IMRA', igual(e.IMT, e.IMAW * e.IMAH * 255))
        e.si(e.CLN, opaca)

        topa = self._topa

        def escribe():
            """El color COLOR en el píxel I"""
            def recortado():
                e.pon('A', e.lee(e.BCL + e.I))
                e.si(ex(254) < e.A, lambda: e.escribe(e.I + pin.LZ, e.COLOR),
                     lambda: e.si(e.A, borde))

            def borde():
                e.pon('A', 255)
                e.pon('CR', e.COLOR % 256)
                e.pon('CG', e.COLOR // 256 % 256)
                e.pon('CB', e.COLOR // 65536)
                pin.compone()
            e.si(e.CLN, recortado, lambda: e.escribe(e.I + pin.LZ, e.COLOR))

        def reducida():
            # las dos filas de muestras de cada píxel
            for k, r in ((0, 'IMRP0'), (2, 'IMRP1')):
                e.pon('IMTV', e.IMVV + getattr(e, 'IMOV%d' % k))
                topa('IMTV', SESGO_U + SESGO_U // 2)
                e.pon(r, e.IMTV * e.IMAV // (UNO * 256) * e.IMAW + e.IMAB)

            def pixel():
                for k, d in ((0, 'IMTU'), (1, 'IMTV')):
                    e.pon(d, e.IMUU + getattr(e, 'IMOU%d' % k))
                    topa(d, SESGO_U + SESGO_U // 2)
                    e.pon(d, getattr(e, d) * e.IMAU // (UNO * 256))
                e.pon('IMSUM', e.lee(e.IMRP0 + e.IMTU) + e.lee(e.IMRP0 + e.IMTV)
                      + e.lee(e.IMRP1 + e.IMTU) + e.lee(e.IMRP1 + e.IMTV)
                      + 2 * (1 + (1 << 12) + (1 << 24)))

                def pinta():
                    e.pon('COLOR', e.IMSUM // (1 << 26) % 256 * 65536
                          + e.IMSUM // (1 << 14) % 256 * 256
                          + e.IMSUM // 4 % 256)
                    escribe()
                    e.pon('IMUU', e.IMUU + e.IMUX - SESGO_U)
                    e.pon('I', e.I + 1)
                    e.pon('X', e.X + 1)
                e.si(e.IMSUM < 1020 * P36, lambda: (
                    e.pon('IMRA', 0), e.pon('X', e.IMRZ)), pinta)
            e.mientras(e.X < e.IMRZ, pixel)

        def ampliada():
            self._fila_ampliada()

            def pixel():
                self._columnas()
                med = 2560 * (1 + (1 << 24))
                e.pon('IMA', e.IMRP0 * (64 - e.IMK) + e.IMRP1 * e.IMK + med)
                e.pon('IMB', e.IMRQ0 * (64 - e.IMK) + e.IMRQ1 * e.IMK + med)

                def pinta():
                    e.pon('COLOR', e.IMA // (1 << 36) % 256 * 65536
                          + e.IMB // 4096 % 256 * 256 + e.IMA // 4096 % 256)
                    escribe()
                    e.pon('IMUU', e.IMUU + e.IMUX - SESGO_U)
                    e.pon('I', e.I + 1)
                    e.pon('X', e.X + 1)
                e.si(e.IMB // (1 << 24) < 255 * 4096 + 2560, lambda: (
                    e.pon('IMRA', 0), e.pon('X', e.IMRZ)), pinta)
            e.mientras(e.X < e.IMRZ, pixel)
        e.pon('Y', e.IMRY)

        def fila():
            e.pon('X', e.IMRX)
            e.pon('I', e.Y * e.W + e.X)
            self._a_su_fila()
            e.si(e.IMLIA, ampliada, reducida)
            e.pon('Y', e.Y + 1)
        e.mientras((e.Y < e.IMRW) * e.IMRA, fila)

    def _contorno(self):
        """Aristas del paralelogramo en el acumulador del pintor"""
        e, B = self.e, self.pin.B
        e.pon('REGLA', 0)

        def punto(d, k):
            for eje in 'XY':
                if k == 3:
                    e.pon(eje + d, getattr(e, 'IM%s1' % eje)
                          + getattr(e, 'IM%s2' % eje) - getattr(e, 'IM%s0' % eje))
                else:
                    e.pon(eje + d, getattr(e, 'IM%s%d' % (eje, k)))
        for a, b in ((0, 1), (1, 3), (3, 2), (2, 0)):
            punto('0', a)
            punto('1', b)
            self.pin.arista()

    def _pasa(self):
        e, pin = self.e, self.pin
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + pin.CL))
        e.pon('IMYA', e.H)          # ninguna fila todavía
        # al ampliar se interpola entre muestras; al reducir se promedia
        e.pon('IMLIA', (e.IMAW < e.IMPXU + 1) * (e.IMAH < e.IMPXV + 1))
        e.pon('IMLIM', (e.IMMW < e.IMPXU + 1) * (e.IMMH < e.IMPXV + 1) * e.IMHAYM)
        # sin giro, la v es la misma en toda la fila
        e.pon('IMREC', igual(e.IMUY, SESGO_U) * igual(e.IMVX, SESGO_U))
        e.pon('IMCA', e.IMCA * e.IMREC * (1 - e.IMLIA))

        def nivel():
            """Como `recorta`, pero la cobertura la da la máscara"""
            for d, a, b, f in (('CX0', 'CX0', 'MINX', pin._max),
                               ('CY0', 'CY0', 'MINY', pin._max),
                               ('CX1', 'CX1', 'MAXX', pin._min),
                               ('CY1', 'CY1', 'MAXY', pin._min)):
                f(d, getattr(e, a), getattr(e, b))
            pin._max('IMZN', e.NIVEL, e.CLN + 1)
            e.si(e.NPL - e.USO < e.IMZN, lambda: (
                e.pon('IMZN', 0), e.pon('CX1', e.CX0)))
            e.si(e.IMZN, lambda: (
                e.pon('BCLN', (e.IMZN - 1) * e.NPX + pin.CL),
                pin._nivel_nuevo(e.IMZN)))
            for n in CAJA:
                e.pon('IMZ' + n, getattr(e, n))
        e.si(e.IMZ, nivel)

        def pixel():
            # u y v en el primer píxel visible de la fila
            e.si(1 - igual(e.IMYA, e.Y), lambda: (
                self._a_su_fila(), e.si(e.IMREC, prepara_fila)))
            e.si(e.IMZN, lambda: e.escribe(e.BCLN + e.I, 0))
            # donde no se va a ver no hace falta el color
            e.pon('IMVE', e.A)
            e.si(e.CLN * e.A, lambda: e.pon('IMVE', e.lee(e.BCL + e.I)))
            e.pon('IMBOR', (e.IMVE < 255) + (e.A < 255))
            e.si(e.MSK * (1 - e.KNO) * (1 - (0 < e.IMZ)), lambda: e.pon(
                'IMVE', e.lee(pin._plano(e.MSK) + e.I) * e.IMVE))
            e.si(e.IMVE, cubierto)
            e.pon('IMUU', e.IMUU + e.IMUX - SESGO_U)
            e.pon('IMVV', e.IMVV + e.IMVX - SESGO_U)

        def situa(k):
            """IMTU, IMTV: la muestra `k` del píxel, o su centro si es None"""
            for t, a, o in (('IMTU', 'IMUU', 'IMOU%d'), ('IMTV', 'IMVV', 'IMOV%d')):
                if k is None:
                    s = SESGO_U
                    e.pon(t, getattr(e, a))
                else:
                    s = SESGO_U + SESGO_U // 2
                    e.pon(t, getattr(e, a) + getattr(e, o % k))
                tt = getattr(e, t)
                e.si(tt < s, lambda t=t: e.pon(t, 0),
                     lambda t=t, tt=tt, s=s: e.pon(t, tt - s))
                e.si(ex(UNO - 1) < tt, lambda t=t: e.pon(t, UNO - 1))

        def prepara_fila():
            for k, a, m in ((0, 'IMRP0', 'IMRM0'), (2, 'IMRP1', 'IMRM1')):
                e.pon('IMTV', e.IMVV + getattr(e, 'IMOV%d' % k))
                self._topa('IMTV', SESGO_U + SESGO_U // 2)
                e.si(1 - e.IMLIA, lambda: e.pon(
                    a, e.IMTV * e.IMAV // (UNO * 256) * e.IMAW + e.IMAB))
                e.si(e.IMHAYM, lambda: e.pon(
                    m, e.IMTV * e.IMMV // (UNO * 256) * e.IMMW + e.IMMB))
            e.si(e.IMLIA, self._fila_ampliada)
            e.si(e.IMCA, lambda: tramo('V', e.IMVV, e.IMVY, e.IMAV, e.IMAH))

        def tramo(d, o, paso, a, n):
            """IMC`d`0..1: lo que ocupa el píxel, en 1/256 de grupo"""
            self._signo('IMT', 'IMU', paso, ex(SESGO_U))
            for k in (0, 1):
                t = 'IMC%s%d' % (d, k)
                e.pon(t, o + e.IMU // 2 if k else o - e.IMU // 2)
                self._topa(t, SESGO_U)
                e.pon(t, getattr(e, t) * a // UNO)

        def reparto(d, i, w, n, cuerpo):
            """cuerpo() con cada grupo del tramo en `i` y su peso en `w`"""
            a, z = getattr(e, 'IMC%s0' % d), getattr(e, 'IMC%s1' % d)
            e.pon(i, a // 256)

            def uno():
                ii = getattr(e, i)
                e.pon(w, 256)
                e.si(ii * 256 < a, lambda: e.pon(w, ii * 256 + 256 - a))
                e.si(z < ii * 256 + 256, lambda: e.pon(
                    w, getattr(e, w) + z - (ii * 256 + 256)))
                e.si(ii < n, cuerpo)
                e.pon(i, ii + 1)
            e.mientras(getattr(e, i) * 256 < z, uno)

        def en_caja():
            tramo('U', e.IMUU, e.IMUX, e.IMAU, e.IMAW)
            for c in ('IMA', 'IMB', 'IMCP'):
                e.pon(c, 0)

            def fila_():
                def grupo():
                    e.pon('IMU', e.IMCX * e.IMCY)
                    q = e.IMQ
                    e.pon('IMQ', e.lee(e.IMJ * e.IMAW + e.IMI + e.IMAB))
                    e.pon('IMA', (q // (1 << 24) % 4096 * P32 + q % 4096)
                          * e.IMU + e.IMA)
                    e.pon('IMB', (q // P36 * P32 + q // 4096 % 4096)
                          * e.IMU + e.IMB)
                    e.pon('IMCP', e.IMCP + e.IMU)
                reparto('U', 'IMI', 'IMCX', e.IMAW, grupo)
            reparto('V', 'IMJ', 'IMCY', e.IMAH, fila_)

            def media():
                def campo(v):
                    return (v * 4 + e.IMCP // 2) // e.IMCP
                e.pon('IMSUM', campo(e.IMB // P32) * P36
                      + campo(e.IMA // P32) * (1 << 24)
                      + campo(e.IMB % P32) * 4096 + campo(e.IMA % P32))
            e.si(e.IMCP, media, lambda: muestras(
                'IMSUM', e.IMAU, e.IMRP0, e.IMRP1, False))

        def muestras(d, ancho, f0, f1, solo):
            for k, c in ((0, 'IMI'), (1, 'IMK')):
                e.pon('IMTU', e.IMUU + getattr(e, 'IMOU%d' % k))
                self._topa('IMTU', SESGO_U + SESGO_U // 2)
                e.pon(c, e.IMTU * ancho // (UNO * 256))
            leidas = [e.lee(f + c) for f in (f0, f1) for c in (e.IMI, e.IMK)]
            if solo:
                leidas = [v % 4096 for v in leidas]
            e.pon(d, leidas[0] + leidas[1] + leidas[2] + leidas[3])

        def recto():
            """Lo mismo que lo de abajo, con las filas ya sabidas, y la máscara
            primero: si es cero no hay más que hacer"""
            e.si(e.IMHAYM, lambda: e.si(
                e.IMLIM, lambda: (situa(None), lineal('IMSM', 'M')),
                lambda: muestras('IMSM', e.IMMU, e.IMRM0, e.IMRM1, True)))

            def ampliado():
                self._columnas()
                med = 512 * (1 + (1 << 24))
                e.pon('IMA', e.IMRP0 * (64 - e.IMK) + e.IMRP1 * e.IMK + med)
                e.pon('IMB', e.IMRQ0 * (64 - e.IMK) + e.IMRQ1 * e.IMK + med)
                junta('IMSUM')
            e.si(e.IMSM + (1 - e.IMHAYM), lambda: e.si(
                e.IMLIA, ampliado,
                lambda: e.si(e.IMCA, en_caja, lambda: muestras(
                    'IMSUM', e.IMAU, e.IMRP0, e.IMRP1, False))))

        def girado():
            e.si(1 - e.IMLIA * (e.IMLIM + 1 - e.IMHAYM), cuatro)
            e.si(e.IMLIA + e.IMLIM, centro)

        def junta(d):
            e.pon(d, e.IMB // (1 << 34) * 4096 + e.IMA // (1 << 34))
            e.pon(d, getattr(e, d) * 4096 + e.IMB % (1 << 24) // 1024)
            e.pon(d, getattr(e, d) * 4096 + e.IMA % (1 << 24) // 1024)

        def cuatro():
            for k in range(4):
                situa(k)
                e.si(1 - e.IMLIA, lambda: e.pon('IMSUM', e.lee(
                    e.IMTV * e.IMAV // (UNO * 256) * e.IMAW
                    + e.IMTU * e.IMAU // (UNO * 256) + e.IMAB) + e.IMSUM))
                e.si(e.IMHAYM * (1 - e.IMLIM), lambda: e.pon('IMSM', e.lee(
                    e.IMTV * e.IMMV // (UNO * 256) * e.IMMW
                    + e.IMTU * e.IMMU // (UNO * 256) + e.IMMB) % 4096
                    + e.IMSM))

        def lineal(d, l):
            """Media de los cuatro vecinos del centro, con pesos de 1/64"""
            def dato(c):
                return getattr(e, 'IM%s%s' % (l, c))
            for t, a, n, i, f in (('IMTU', 'U', 'W', 'IMI', 'IMK'),
                                  ('IMTV', 'V', 'H', 'IMJ', 'IMN')):
                e.pon(f, getattr(e, t) * dato(a) // (UNO * 4))
                ff = getattr(e, f)
                e.si(ff < 32, lambda f=f: e.pon(f, 0),
                     lambda f=f, ff=ff: e.pon(f, ff - 32))
                e.pon(i, ff // 64)
                e.pon(f, ff % 64)
                e.si(dato(n) < getattr(e, i) + 2, lambda i=i, f=f, n=n: (
                    e.pon(f, 0), e.pon(i, dato(n) - 1)))
            # los campos pasan de 12 a 24 bits: pares en IMA, impares en IMB
            med = 512 * (1 + (1 << 24))
            e.pon('IMA', med)
            e.pon('IMB', med)
            for dy in (0, 1):
                for dx in (0, 1):
                    e.pon('IMU', (e.IMN if dy else 64 - e.IMN)
                          * (e.IMK if dx else 64 - e.IMK))

                    def suma(dy=dy, dx=dx):
                        q = e.IMQ
                        e.pon('IMQ', e.lee((e.IMJ + dy) * dato('W')
                                           + e.IMI + dx + dato('B')))
                        if l == 'M':
                            e.pon('IMA', q % 4096 * e.IMU + e.IMA)
                            return
                        e.pon('IMA', (q // (1 << 24) % 4096 * (1 << 24)
                                      + q % 4096) * e.IMU + e.IMA)
                        e.pon('IMB', (q // (1 << 36) * (1 << 24)
                                      + q // 4096 % 4096) * e.IMU + e.IMB)
                    e.si(e.IMU, suma)
            # en total 4, como al sumar cuatro muestras
            if l == 'M':
                e.pon(d, e.IMA % (1 << 24) // 1024)
                return
            junta(d)

        def centro():
            situa(None)
            e.si(e.IMLIA, lambda: lineal('IMSUM', 'A'))
            e.si(e.IMLIM, lambda: lineal('IMSM', 'M'))

        def cubierto():
            e.pon('IMSUM', 0)
            e.pon('IMSM', 0)
            e.si(e.IMREC, recto, girado)
            e.si(e.IMSM + (1 - e.IMHAYM), con_color)

        def con_color():
            e.pon('IMA0', e.A)
            e.pon('IMT', e.IMSUM // (1 << 36))

            def tinta():
                # IMSUM % 4096: cuánta tinta
                e.pon('A', (e.IMSUM % 4096 * e.A + 510) // 1020)
                e.si(ex(255) < e.RR, lambda: e.pon('A', 0))
                for c, r in (('CR', 'RR'), ('CG', 'RG'), ('CB', 'RB')):
                    e.pon(c, getattr(e, r))

            def color():
                def media(c, d):
                    v = e.IMSUM if d == 1 else e.IMSUM // d
                    e.pon(c, v % 4096)

                for c, d in (('CR', 1), ('CG', 1 << 12), ('CB', 1 << 24)):
                    media(c, d)

                def llena():
                    for c in ('CR', 'CG', 'CB'):
                        e.pon(c, (getattr(e, c) + 2) // 4)

                def parcial():
                    for c in ('CR', 'CG', 'CB'):
                        e.pon(c, (getattr(e, c) * 255 + e.IMT // 2) // e.IMT)
                        e.si(ex(255) < getattr(e, c),
                             lambda c=c: e.pon(c, 255))
                    e.pon('A', (e.IMT * e.A + 510) // 1020)
                e.si(igual(e.IMT, 1020), llena,
                     lambda: e.si(e.IMT, parcial, lambda: e.pon('A', 0)))
            e.si(e.IMSOLO, tinta, color)

            def sin_matte():
                """El color venía ya multiplicado por la opacidad"""
                for c, m in (('CR', e.IMMR), ('CG', e.IMMG), ('CB', e.IMMAZ)):
                    v = getattr(e, c)

                    def menos(c=c, m=m, v=v):
                        e.pon('IMT', (m - v) * 1020 // e.IMSM)
                        e.si(m < e.IMT, lambda: e.pon('IMT', m))
                        e.pon(c, m - e.IMT)

                    def mas(c=c, m=m, v=v):
                        e.pon('IMT', (v - m) * 1020 // e.IMSM + m)
                        e.si(ex(255) < e.IMT, lambda: e.pon('IMT', 255))
                        e.pon(c, e.IMT)
                    e.si(v < m, menos, mas)
            e.si(e.IMMAT * e.IMHAYM * (1 - e.IMSOLO) * (0 < e.IMSM), sin_matte)
            e.si(e.IMHAYM, lambda: e.pon('A', (e.IMSM * e.A + 510) // 1020))
            e.pon('COLOR', (e.CB * 256 + e.CG) * 256 + e.CR)

            def figura():
                e.si(e.CLN, lambda: pin._por(e.lee(e.BCL + e.I)))
                e.escribe(e.BCLN + e.I, e.A)

            def compone():
                e.pon('IMT', e.BORDES)
                pin.compone()
                # lo transparente de la foto no es un borde
                e.si(1 - (0 < e.IMBOR), lambda: e.pon('BORDES', e.IMT))
            e.si(e.IMZN, figura, lambda: e.si(e.A, compone))
            e.pon('A', e.IMA0)

        pin._barre(pixel)
        pin.camino_vacio()


COTA = 1 << 15              # sesgo y magnitud máxima de un coeficiente
# a cuántos octavos se puede sacar un JPEG, además de entero y de solo el DC
ESCALAS = 6, 5, 4, 3, 2
CORTES = 2, 9, 20, 35, 63   # últimos de una diagonal del zigzag
