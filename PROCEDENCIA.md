# Procedencia

Lo que no es original de Corchete, o sigue de cerca a otro programa.

- **Fuentes de reserva** (`generador/fuentes_reserva_datos.py` y, por tanto, `lector.bf`): subconjunto modificado de Liberation 2.1.5, bajo la SIL Open Font License 1.1. Texto, avisos y cambios en [`generador/LICENCIA-fuentes-reserva.txt`](generador/LICENCIA-fuentes-reserva.txt).
- **JPEG** (`generador/jpeg.py` y `generador/dct_runtime.py`): la transformada inversa sigue `jidctint.c`, de libjpeg. *This software is based in part on the work of the Independent JPEG Group.*
- **CCITT** (`generador/ccitt.py`): la inserción de cambios de cada línea sigue el método de Xpdf (`addPixels` y `addPixelsNeg`; Glyph & Cog, GPL).
- **Mallas** (`generador/mallas.py`, modelo de referencia en Python): los puntos interiores de un parche de Coons y el corte de cada cuadrado en dos triángulos siguen a MuPDF (Artifex, AGPL).
- **Fuentes estándar** (`generador/fuentes_estandar_datos.py`): anchos y métricas de las 14 fuentes de PDF, de los ficheros AFM de Adobe, y nombres de glifo de la Adobe Glyph List.
- **Tablas de las normas**: ISO 32000-1 (PDF), ITU-T T.4 y T.6 (CCITT), T.81 (JPEG), T.88 (JBIG2) y T.800 (JPEG 2000).

La primera versión pública llevaba además `generador/jbig2.py`, que traducía parte de jbig2dec (AGPL), y `generador/jpx.py`, que seguía a OpenJPEG (BSD de 2 cláusulas). No se usaban para generar el motor y se han retirado; JBIG2 y JPEG 2000 están ahora en `jbig2_rt.py` y `jpx_rt.py`.
