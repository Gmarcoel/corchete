"""Copia aparte de un PDF que no cabe donde se leen enteros los demás.

Hace falta con los cifrados, que se descifran ahí de una vez (cifra_rt.py), y
sale a cuenta cuando una página va y viene tanto por el fichero que ya ha pedido
más de lo que ocupa.  Con ella llena, la primera ventana es la copia entera.
"""
MAX = 16_000_000            # octetos


def pasa(p, de, desde, a, hasta, cuantos):
    """`cuantos` celdas de la zona `de`, desde la celda `desde`, a la zona `a`,
    desde `hasta`.  Gasta las tres celdas."""
    def una():
        p.dyn_leer(de, desde, 'RG_C')
        p.dyn_escribir(a, hasta, 'RG_C')
        p.b.add(p.c[desde], 1)
        p.b.add(p.c[hasta], 1)
        p.b.sub(p.c[cuantos], 1)
    p.b.while_(p.c[cuantos], una)
