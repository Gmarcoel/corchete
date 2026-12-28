"""Anotaciones de una página: recorre /Annots y dice qué hay que pintar.

No inventa apariencias.  Una anotación visible se pinta con el formulario de su
/AP /N, que ejecuta el lector como cualquier otro; `Geometria.coloca` calcula la
matriz que lo lleva a su /Rect (12.5.5).  De las que no traen /AP solo se pinta
el borde de un enlace, que está descrito en /Border, /BS y /C (12.5.4).

La posición en la lista queda en AN_SIG entre una anotación y la siguiente, así
que no hay tope de anotaciones.
"""

CELDAS = ('AN_SIG', 'AN_QUEDA', 'AN_N', 'AN_OFF', 'AN_VALE', 'AN_C', 'AN_F',
          'AN_F2', 'AN_P', 'AN_P2', 'AN_HAY', 'AN_VIS', 'AN_FLAGS', 'AN_OK',
          'AN_D', 'AN_FORM', 'AN_FORM_OK', 'AN_BORDE', 'AN_GMAS',
          'AN_S', 'AN_M')


class Anotaciones:
    """`g` da acceso a la geometría y al pintor: `pon(nombre, celda)`,
    `corre(metodo)`, `celda(nombre)`, `guion(celda)`, `sin_guiones()` y
    `estado_inicial()`."""

    def __init__(self, pars):
        self.p = pars
        self.b = pars.b
        self.c = pars.c
        self.g = None           # lo pone el lector
        pars._asegurar_celdas(*CELDAS, *('ANOT_R%s%d' % (k, i)
                                         for i in range(4) for k in 'SV'))

    def _busca(self, donde, clave, cuerpo):
        """cuerpo() con AN_P en el valor de `clave`, seguidas las referencias."""
        p = self.p
        p.scan_key_dict(donde, clave, 'AN_P', 'AN_HAY')
        p.si('AN_HAY', lambda: (p.saltar_ws('AN_P'), cuerpo()))

    def _numeros(self, n, cada, pos='AN_P'):
        """Con `pos` en un `[`, cada(i) por número: NR_S y MAT_V8."""
        p = self.p
        p.resolver_ref_en(pos)
        p.saltar_ws(pos)
        p.leer_pdf(pos, 'AN_C')
        p.igual('AN_C', 91, 'AN_F')
        p.si('AN_F', lambda: (self.b.add(self.c[pos], 1),
                              p.leer_lista_num(pos, n, cada)))

    def empieza(self):
        """Principio de la página: deja la lista lista para `siguiente`."""
        p = self.p
        p.poner('AN_QUEDA', 0)

        def hay():
            p.resolver_ref_en('AN_P')
            p.saltar_ws('AN_P')
            p.leer_pdf('AN_P', 'AN_C')
            p.igual('AN_C', 91, 'AN_QUEDA')
            p.copiar('AN_P', 'AN_SIG')
            self.b.add(self.c['AN_SIG'], 1)
        self._busca('PAGEOFF', b'/Annots', hay)

    def siguiente(self):
        """Lee un elemento.  Si hay que pintar algo, AN_FORM_OK (con el
        formulario en AN_FORM y el sitio en ANOT_RS/RV) o AN_BORDE."""
        p, b, c = self.p, self.b, self.c
        for n in ('AN_VALE', 'AN_FORM_OK', 'AN_BORDE'):
            p.poner(n, 0)
        p.saltar_ws('AN_SIG')
        p.menor('AN_SIG', 'LEN', 'AN_QUEDA')

        def lee():
            p.leer_pdf('AN_SIG', 'AN_C')
            p.igual('AN_C', 93, 'AN_F')
            p.si('AN_F', lambda: p.poner('AN_QUEDA', 0))
            p.igual('AN_C', 60, 'AN_F2')
            p.copiar('AN_SIG', 'AN_OFF')

            def escrita_aqui():
                p.poner('AN_VALE', 1)
                # una clave que no existe deja S_POS detrás del diccionario
                p.scan_key_dict('AN_SIG', b'/\x01', 'AN_P', 'AN_HAY')
                p.copiar('S_POS', 'AN_SIG')

            def referencia():
                p.copiar('AN_SIG', 'AN_P')
                p.parsear_ref('AN_P', 'AN_N', 'AN_OK')
                p.si_cero('AN_OK', lambda: b.add(c['AN_SIG'], 1))
                p.si('AN_OK', lambda: (
                    p.copiar('AN_P', 'AN_SIG'),
                    p.buscar_off('AN_N', 'AN_OFF', 'AN_VALE')))
            p.copiar('AN_F2', 'AN_F')
            p.si('AN_F', escrita_aqui)
            p.si_cero('AN_F', referencia)
        p.si('AN_QUEDA', lee)
        p.si('AN_VALE', self._mira)

    def _es(self, palabra, sale):
        p = self.p
        p.copiar('AN_P', 'AN_P2')
        p.consumir_palabra('AN_P2', palabra, sale)

    def _mira(self):
        p, b, c, g = self.p, self.b, self.c, self.g
        p.poner('AN_VIS', 1)
        p.poner('AN_BORDE', 0)

        def subtipo():
            self._es(b'/Popup', 'AN_F')
            p.si('AN_F', lambda: p.poner('AN_VIS', 0))
            self._es(b'/Link', 'AN_BORDE')
        self._busca('AN_OFF', b'/Subtype', subtipo)

        def banderas():
            p.leer_entero('AN_P', 'AN_FLAGS', 'AN_OK')
            g.pon('V', c['AN_FLAGS'])
            g.corre('oculta')
            p._si_addr(g.celda('V'), lambda: p.poner('AN_VIS', 0))
        self._busca('AN_OFF', b'/F', banderas)

        def capa():
            p.emitir_ocg_eval_valor_pdf('AN_P', 'AN_F')
            p.si_cero('AN_F', lambda: p.poner('AN_VIS', 0))
        self._busca('AN_OFF', b'/OC', capa)

        p.poner('AN_D', 0)

        def esquina(i):
            p.copiar('NR_S', 'ANOT_RS%d' % i)
            p.copiar('MAT_V8', 'ANOT_RV%d' % i)
            if i == 3:
                p.poner('AN_D', 1)
        self._busca('AN_OFF', b'/Rect', lambda: self._numeros(4, esquina))
        p.si_cero('AN_D', lambda: p.poner('AN_VIS', 0))
        p.si_cero('AN_VIS', lambda: p.poner('AN_BORDE', 0))
        p.si('AN_VIS', lambda: self._busca('AN_OFF', b'/AP', self._apariencia))
        p.si('AN_FORM_OK', lambda: p.poner('AN_BORDE', 0))
        p.si('AN_BORDE', self._borde)

    # --- la apariencia ---
    def _apariencia(self):
        p = self.p
        p.poner('AN_BORDE', 0)
        p.resolver_valor_dict('AN_P', 'AN_D', 'AN_OK')

        def normal():
            p.resolver_valor_dict('AN_P', 'AN_FORM', 'AN_FORM_OK')

            def cual():
                # un flujo lleva /Length; si no, es un diccionario de estados
                p.scan_key_dict('AN_FORM', b'/Length', 'AN_P', 'AN_HAY')
                p.si_cero('AN_HAY', self._estado)
            p.si('AN_FORM_OK', cual)
        p.si('AN_OK', lambda: self._busca('AN_D', b'/N', normal))

    def _estado(self):
        """El estado es /AS; si falta, el valor del campo o de su padre."""
        p, b, c = self.p, self.b, self.c
        p.copiar('AN_FORM', 'AN_D')
        p.poner('AN_FORM_OK', 0)
        p.poner('AN_OK', 0)

        def nombre():
            p.leer_pdf('AN_P', 'AN_C')
            p.igual('AN_C', 47, 'AN_F')
            p.si('AN_F', lambda: (
                b.add(c['AN_P'], 1),
                p.consumir_nombre_sin_slash('AN_P', 'NAME_LEN', 'NAME_HASH',
                                            'AN_OK')))
        self._busca('AN_OFF', b'/AS', nombre)
        p.si_cero('AN_OK', lambda: self._busca('AN_OFF', b'/V', nombre))

        def padre():
            p.resolver_valor_dict('AN_P', 'AN_P2', 'AN_F')
            p.si('AN_F', lambda: self._busca('AN_P2', b'/V', nombre))
        p.si_cero('AN_OK', lambda: self._busca('AN_OFF', b'/Parent', padre))

        def busca():
            p.scan_key_dict('AN_D', b'/\x01', 'AN_P', 'AN_HAY')
            p.copiar('S_POS', 'AN_P')       # donde acaba el diccionario
            p.buscar_nombre_ref('AN_D', 'AN_FORM', 'AN_FORM_OK', 'AN_P')
        p.si('AN_OK', busca)

    # --- el borde de un enlace ---
    def _borde(self):
        """Solo si lo piden /Border o /BS, y con el color de /C."""
        p, b, c, g = self.p, self.b, self.c, self.g
        g.estado_inicial()
        p.poner('AN_BORDE', 0)
        g.corre('borde_empieza')
        g.sin_guiones()

        def ancho():
            p.poner('AN_BORDE', 1)
            g.pon('ANCHO8', c['MAT_V8'])

        def guiones():
            g.sin_guiones()
            self._numeros(4, lambda _i: g.guion(c['MAT_V8']))

        def border():
            def cada(i):
                if i == 2:
                    ancho()
            self._numeros(3, cada)
            p.saltar_ws('AN_P')
            guiones()
        self._busca('AN_OFF', b'/Border', border)

        def estilo():
            p.poner('AN_BORDE', 1)
            g.corre('borde_empieza')
            g.sin_guiones()
            p.resolver_valor_dict('AN_P', 'AN_D', 'AN_OK')
            self._busca('AN_D', b'/W', lambda: (
                p.leer_num_fijo('AN_P', 'AN_S', 'AN_M', 'AN_OK'), ancho()))
            p.poner('AN_GMAS', 0)
            self._busca('AN_D', b'/S', lambda: self._es(b'/D', 'AN_GMAS'))

            def con_guiones():
                b.set(c['MAT_V8'], 3 * 10 ** 8)
                g.guion(c['MAT_V8'])

                def lista():
                    # el /D encontrado puede ser el valor de /S
                    self._es(b'/D', 'AN_F')
                    p.si('AN_F', lambda: p.copiar('AN_P2', 'AN_P'))
                    p.saltar_ws('AN_P')
                    p.leer_pdf('AN_P', 'AN_C')
                    p.igual('AN_C', 91, 'AN_F')
                    p.si('AN_F', guiones)
                self._busca('AN_D', b'/D', lista)
            p.si('AN_GMAS', con_guiones)
        self._busca('AN_OFF', b'/BS', estilo)

        def color(i):
            g.pon('AB%dM' % i, c['MAT_V8'])
            b.set(g.celda('ANC'), i + 1)

        def con_color():
            b.clear(g.celda('ANC'))
            self._numeros(4, color)
        self._busca('AN_OFF', b'/C', con_color)
        for i in range(4):
            g.pon('AR%dS' % i, c['ANOT_RS%d' % i])
            g.pon('AR%dM' % i, c['ANOT_RV%d' % i])
        g.corre('borde')
        # sin grosor o con /C [] no hay borde
        p._si_cero_addr(g.celda('SIGUE'), lambda: p.poner('AN_BORDE', 0))
