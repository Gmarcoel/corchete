# Corchete

A ver, esto es un lector de PDF hecho en brainfuck. Para quien no lo sepa, es un lenguaje de programación con solo 8 instrucciones (`>` `<` `+` `-` `.` `,` `[` `]`), vamos, que opera básicamente a nivel de memoria. Por eso nadie hace nada con esto más allá de un hello world, ni siquiera un llm sota. Por eso uso python para generar ese código brainfuck. Esto básicamente es un motor que dibuja, no tiene ni visor ni nada interesante.

## Qué hace un lector de PDF

Un PDF por dentro es una lista de órdenes, tipo ve aquí, traza esta línea, rellena de rojo, pon una A. El lector las va siguiendo y saca la imagen.

Primero hay que encontrar la página, que para eso el PDF trae un índice. A veces viene roto y toca buscar por todo el fichero. Luego hay que descomprimirla, porque casi todo va en zip, y eso lo hacemos a trozos según hace falta.

Después toca leer las órdenes. Vamos letra a letra y es lentísimo, así que las de dibujar líneas, que suelen ser casi todas, las leemos del tirón.

Las letras son dibujitos de curvas que vienen en el propio PDF, así que se pintan como todo lo demás. Si no vienen ponemos unas nuestras (bueno, de Liberation).

Las imágenes son un coñazo porque hay mil formatos: JPEG, JPEG 2000, los de los faxes... Las vamos encogiendo según salen para no tener que guardarlas enteras, cuando el formato deja.

Y al final pintar, que es mirar cuánto tapa cada dibujo de cada píxel y mezclar el color.

Un lector normal tira de librerías para la mitad de esto. Aquí no hay, está todo en brainfuck.

## Qué tiene de especial este

Que en brainfuck no hay nada. No hay librerías, ni variables, ni funciones, ni decimales. Ni siquiera hay suma: solo sabe sumar uno. Para sumar dos números haces un bucle que va quitando de uno y poniendo en el otro, para multiplicar un bucle de esos bucles, y de ahí para arriba hasta un JPEG.

## Por qué es más lento

Por lo mismo: lo que en C es una instrucción, aquí son muchas vueltas por la memoria. Al pasarlo a C se arregla bastante, pero no del todo. Una página normal sale enseguida, una muy bestia puede tardar más de un minuto. Si una pasa de un segundo, se reparte entre los núcleos.

Algunas ideas las hemos sacado de otros: los bordes suaves de font-rs, pintar una sola vez lo que se repite mil veces de kripta, no pintar un fondo hasta que hace falta de solstice, y pillar las cuentas repetidas y hacerlas en bucle de zigzag.

## Qué necesita para funcionar

- **Traductor.** `c/bf2c.c` lee el brainfuck y lo pasa a C. ¿Por qué??? ¿Pero entonces no tiene gracia??? A ver, lo que pasa es que normalmente brainfuck es interpretado, pero es que va demasiado lento, no podíamos hacer eso, sería aburrido (en un intérprete corriente, solo descomprimir 104 bytes son 12.400 millones de pasos). Además, el programa usa números de hasta 2⁶³ y ahí un intérprete corriente, que cuenta de uno en uno, no acabaría. Una cosa más: cada byte que entra se guarda sumándole uno, así un cero del PDF no se confunde con que se ha acabado el fichero. Si lo pruebas con otro traductor, tiene que hacer lo mismo.
- **Memoria.** Brainfuck trabaja sobre una fila de casillas con un número en cada una. Lo típico son 30.000 casillas con números hasta 255. Aquí hacen falta 316 millones, y de 64 bits. Serían 2,5 GB, pero solo se gasta lo que se usa.

## Lo que no dibuja o aproxima

No abre PDFs con contraseña, no pasa de 8192 px de lado, los colores de imprenta van a ojo y las cosas exageradamente grandes se las salta sin avisar. El resto, más o menos bien.

## Archivos

- `lector.bf.d/`: el programa completo, 2,4 GiB, partido en 51 trozos de unos 49 MiB.
- `generador/`: python para generar el bf.
- `reproducir.sh`: regenera `lector.bf` y comprueba que sale igual.
- `construir.sh`: monta y verifica `lector.bf`, lo traduce a C y compila todo.
- `host.c`: lo que ejecutas. Lanza el motor, le va pasando el PDF y guarda el PPM. No analiza ni reescribe el PDF.
- `c/bf2c.c`: traduce `lector.bf` a `lector.c`.
- `c/dividir.c`: trocea `lector.c` para compilar en paralelo.
- `c/pruebas.sh` y `c/pruebas/`: pruebas pequeñas de esas dos herramientas.

## Compilar

Hacen falta `cc`, `make`, `sh` y `sha256sum` o `shasum`. La primera build tarda unos 5 minutos y ocupa varios GB. Al final quedan `lector-fast` (host) y `lector_fast` (motor).

    ./construir.sh

Se puede cambiar el compilador con `CC=clang ./construir.sh` o los hilos con `JOBS=8 ./construir.sh`. Las siguientes builds reutilizan lo que no ha cambiado.

## Uso

    ./lector-fast documento.pdf 1000 salida 1

Argumentos: PDF, lado mayor en píxeles, prefijo de salida y páginas. Escribe `salida_p1.ppm`, `salida_p2.ppm`, etc., y saca por stdout líneas JSON con tiempos y estado.

Si no te fías de `host.c`, el motor va también sin él. Le metes el PDF por la entrada y escupe la imagen, solo que tiene que ocupar menos de 3,7 MB:

    { printf '1000 1 %d\n' $(wc -c < documento.pdf); cat documento.pdf; } | ./lector_fast > pagina.ppm

El 1000 es el lado y el 1 la página.

## Limpiar

    rm -rf lector.bf lector.bf.tmp* lector.c bf2c dividir build_cache lector_fast lector-fast

## Licencia

MITNC-1.0 (MIT + NO CLAUDE), salvo lo que viene de otros, que conserva la suya:

- Letras de reserva: Liberation 2.1.5 recortada, con [su licencia](generador/licencia-fuentes.txt) (OFL 1.1).
- JPEG: sigue a libjpeg. *This software is based in part on the work of the Independent JPEG Group.*
- Tablas de códigos chinos, japoneses y coreanos: las de Adobe, con [su licencia](generador/licencia-cmaps.txt) (BSD).
- Medidas y nombres de letras: AFM y Adobe Glyph List, de Adobe.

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
