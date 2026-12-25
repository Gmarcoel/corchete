# Corchete

Lector de PDF que dibuja páginas en PPM. El programa usa solo las ocho órdenes de Brainfuck, pero **no es Brainfuck puro**: lleva marcas que solo entiende su traductor (ver [Qué es Brainfuck y qué no](#qué-es-brainfuck-y-qué-no)). El host le pasa el PDF original al motor; el análisis del PDF y el dibujo los hace el programa.

## Qué es Brainfuck y qué no

- **Marcas.** Las restas, comparaciones, productos, divisiones, desplazamientos, buena parte de los accesos indexados a memoria y algunos saltos del puntero van como marcas: secuencias de las ocho órdenes que en un intérprete corriente no calculan nada y que `c/bf2c.c` cambia por operaciones de C. Por eso `lector.bf` no funciona en un intérprete corriente.
- **Secuencias reconocidas.** Otra parte sí es Brainfuck estándar (núcleos de `generador/puro.py`, accesos por pasillo, carga de la entrada), y `bf2c` la baja a una operación de C cuando la secuencia coincide entera. Los accesos por pasillo dan por hecho que las celdas auxiliares están a cero.
- **Máquina.** Celdas de 64 bits, cinta de 96 millones de celdas y cada octeto de la entrada como valor + 1, con 0 al final (`--mas-uno`).

## Lo que no dibuja o aproxima

- El lado mayor llega a 1024 px; por encima da un error.
- Varios topes descartan contenido **sin avisar**: por ejemplo, Forms de más de 4 MB, fuentes incrustadas de más de 2,5 MB, imágenes de más de 8192 px de ancho o más de 2500 baldosas con contenido complejo. Están como constantes en cada módulo de `generador/`.
- Los mosaicos con baldosas de menos de un píxel cuadrado o con más de un millón visibles se dibujan con una celda más grande.
- Las mallas de parches se parten en 24 trozos fijos, y las funciones muestreadas interpolan hasta 10 entradas.
- CMYK es una conversión aproximada, y no hay perfiles ICC en imágenes, `/Matte` ni `/Interpolate`.
- Faltan apariencias de anotaciones. Los PDF que piden contraseña salen en blanco.

## Archivos

- `lector.bf.d/`: el programa completo, 3,4 GiB, partido en 71 trozos de unos 49 MiB. Los trozos no son programas independientes: solo la concatenación forma el lector válido. `partes.sha256` guarda el SHA-256 y el tamaño de cada trozo; `lector.bf.sha256` guarda el del fichero completo.
- `generador/`: los módulos Python que emiten `lector.bf` (solo biblioteca estándar de Python 3.11 o posterior). Es el sitio para auditar la lógica: el `.bf` es el resultado de ejecutar `generador/lector.py`.
- `reproducir.sh`: regenera `lector.bf` desde `generador/` y comprueba su tamaño y SHA-256.
- `construir.sh`: monta y verifica `lector.bf`, lo traduce a C y compila todo.
- `host.c`: el host y la línea de órdenes. Lanza el motor y guarda el PPM; no analiza ni reescribe el PDF. Para PDFs que no caben en la cinta usa el protocolo de rangos sobre el fichero original.
- `c/bf2c.c`: traduce `lector.bf` a `lector.c`. Es una herramienta de compilación.
- `c/dividir.c`: trocea `lector.c` en 2048 cubos para compilar en paralelo. También es una herramienta de compilación.
- `c/pruebas.sh` y `c/pruebas/`: pruebas pequeñas de las dos herramientas C.

`host.c` acaba en el ejecutable `lector-fast`. `bf2c.c` y `dividir.c` solo se usan durante la compilación.

## Compilar

Hacen falta `cc`, `make`, `sh` y `sha256sum` o `shasum`. La primera build tarda unos 5 minutos y ocupa varios GB entre `lector.bf`, `lector.c` y `build_cache/`. Al final quedan `lector-fast` (host) y `lector_fast` (motor).

```sh
./construir.sh
```

Se puede cambiar el compilador con `CC=clang ./construir.sh` o los hilos con `JOBS=8 ./construir.sh`. Las builds siguientes reutilizan lo que no ha cambiado.

## Regenerar el Brainfuck

Si quieres comprobar que `generador/` produce exactamente `lector.bf`:

```sh
./reproducir.sh
```

Tarda varios minutos, escribe 3,4 GiB en `lector.bf` (más un temporal mientras lo genera) y necesita varios GB de RAM. Usa `PYTHONHASHSEED=0` y comprueba el SHA-256 global contra `lector.bf.sha256`. Para que `reproducir.sh` deje un fichero con otro nombre, pásalo como argumento.

## Uso

```sh
./lector-fast documento.pdf 1000 salida 1
```

Argumentos: PDF, lado mayor en píxeles, prefijo de salida y páginas. Escribe `salida_p1.ppm`, `salida_p2.ppm`, etc., y saca por stdout líneas JSON con tiempos y estado. El host busca `lector_fast` en su misma carpeta.

El host no preprocesa ni analiza el PDF. Por defecto usa el protocolo de rangos sobre el fichero original; si el lector no lo entiende, solo puede usar la vía clásica para PDFs de hasta 3.730.000 bytes y, si el PDF es mayor, da error en vez de recortarlo.

## Limpiar

```sh
rm -rf lector.bf lector.bf.tmp* lector.c bf2c dividir build_cache lector_fast lector-fast
```

## Licencia

MITNC-1.0 (MIT + NO CLAUDE), salvo lo que viene de otros, que conserva la suya: los contornos de las fuentes de reserva (SIL OFL 1.1) y lo que detalla [PROCEDENCIA.md](PROCEDENCIA.md).

<details>
<summary>Texto completo de la licencia</summary>

```text
MIT + NO CLAUDE License (MITNC-1.0)
SPDX-License-Identifier: LicenseRef-MITNC-1.0

Copyright (c) 2026 Guille

Permission is hereby granted, free of charge, to any person or entity (EXCEPT any Excluded Party defined below)
obtaining a copy of this
software, source code, research, prose, documentation, benchmarks,
datasets, weights, configurations, and associated files (the "Work"),
to deal in the Work without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Work, and to permit persons to whom the Work
is furnished to do so, subject to the following conditions:

1. NOTICE AND FLOW-DOWN.
   The above copyright notice, this permission notice, and Section 2
   (NO CLAUDE EXCLUSION) shall be included in all copies or substantial
   portions of the Work. Any redistribution, sublicense, or derivative
   work (including trained weights, datasets, or benchmarks derived from
   the Work) must remain subject to Section 2. Any purported license or
   sublicense to an Excluded Party is void.

2. NO CLAUDE EXCLUSION AND RESERVATION OF RIGHTS.
   This Section 2 is a limitation on the scope of the license grant and
   an express reservation of all rights against Excluded Parties,
   including an express machine-readable and contractual opt-out from
   text and data mining (including under Article 4(3) of EU Directive
   2019/790 and equivalent laws worldwide). No license, permission, or
   right of any kind under copyright, patent, or otherwise is granted
   to any Excluded Party.

   (a) "Excluded Party" means:
       (i)   Anthropic, PBC, its successors and assigns, and any entity
             that controls, is controlled by, or is under common control
             with Anthropic, PBC ("Affiliate", where "control" means
             ownership of more than 50% of voting interests or the direct
             power to direct management or policies);
       (ii)  any officer, director, employee, contractor, or agent when
             acting for, on behalf of, or at the direction of Anthropic,
             PBC or its Affiliates; and
       (iii) any crawler, scraper, training pipeline, evaluation harness,
             model, product, service, or automated system owned, operated,
             or controlled by Anthropic, PBC or its Affiliates (including
             without limitation Claude, Claude Code, ClaudeBot,
             Claude-Web, Claude-User, Claude-SearchBot, anthropic-ai, and
             any successor or internal research model) to the extent
             operating for the benefit of Anthropic, PBC or its Affiliates.

   (b) Excluded Uses. All rights are reserved against any Excluded Party
       with respect to accessing, copying, crawling, scraping, indexing,
       ingesting, training on, pretraining on, post-training on,
       fine-tuning on, reinforcing on, distilling from, evaluating on,
       benchmarking on, generating synthetic data from, modifying,
       distributing, or otherwise using the Work, in whole or in part,
       whether source code, research, prose, documentation, benchmarks,
       datasets, weights, prompts, configurations, or any other material,
       for any purpose whatsoever, including model training, algorithmic
       or compute-multiplier research, safety or alignment evaluation,
       commercial products, or internal research.

   (c) No Pass-Through; Independent Users. No licensee may sublicense,
       transfer, sell, or knowingly provide the Work (or any derivative
       work, dataset, or weights derived from it) to an Excluded Party.
       Merely hosting or publishing the Work on a public repository or
       website does not breach this section. Nothing in Section 2
       restricts independent third-party licensees from using the Work
       with their own chosen tools or services for their own non-Anthropic
       purposes; however, such use grants no license or right of any kind
       to Anthropic, PBC or its Affiliates to retain, train on, evaluate
       on, distill from, or otherwise use the Work.

   (d) Termination and Severability. Any violation of Section 2
       automatically terminates the breaching party's rights under this
       license without affecting the rights of compliant downstream
       recipients. A non-Excluded licensee who cures an unintentional
       breach within 30 days of written notice has its rights reinstated.
       If any part of Section 2 is held unenforceable, no license or right
       is granted to any Excluded Party to the maximum extent permitted by
       law, and all remaining provisions remain in full effect.

3. DISCLAIMER.
   THE WORK IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
   OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
   MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
   IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
   CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
   TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE WORK
   OR THE USE OR OTHER DEALINGS IN THE WORK.
```

</details>
