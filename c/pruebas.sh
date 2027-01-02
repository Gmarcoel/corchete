#!/bin/sh
# Pruebas autocontenidas de c/bf2c.c y c/dividir.c (solo cc y sh).
set -eu
RAIZ=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/pruebas_bf2c_c.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
CC=${CC:-cc}

cc -O2 -Wall -Wextra -o "$TMP/bf2c" "$RAIZ/c/bf2c.c"
cc -O2 -Wall -Wextra -o "$TMP/dividir" "$RAIZ/c/dividir.c"
BF2C="$TMP/bf2c"
DIV="$TMP/dividir"

fallo() {
    echo "FALLO: $*" >&2
    exit 1
}

# --- bf2c: programas BF basicos ---
cat > "$TMP/a.bf" <<'EOF'
+++++[>+++++++++++++<-]>.
EOF
"$BF2C" --mas-uno "$TMP/a.bf" > "$TMP/a.c"
grep -q 'bf_vuelca();' "$TMP/a.c" || fallo "no vuelca la salida"
grep -q 'read(0, bf_ent' "$TMP/a.c" || fallo "falta read(0,...)"
grep -q '(void)tape;' "$TMP/a.c" || fallo "no usa tape absoluto"
cc -O2 -o "$TMP/a" "$TMP/a.c"
[ "$("$TMP/a")" = "A" ] || fallo "salida de a.bf"

# --mas-uno cambia la lectura: 'A' (65) se guarda como 66 -> +1 = 67 ('C')
printf ',+.' > "$TMP/io.bf"
"$BF2C" "$TMP/io.bf" > "$TMP/io_n.c"
cc -O2 -o "$TMP/io_n" "$TMP/io_n.c"
[ "$(printf 'A' | "$TMP/io_n")" = "B" ] || fallo "modo normal ,+."
"$BF2C" --mas-uno "$TMP/io.bf" > "$TMP/io_m.c"
cc -O2 -o "$TMP/io_m" "$TMP/io_m.c"
[ "$(printf 'A' | "$TMP/io_m")" = "C" ] || fallo "modo --mas-uno ,+."
# EOF: con y sin --mas-uno da 0+1 = 1
printf '\001' > "$TMP/uno.esp"
printf '' | "$TMP/io_n" > "$TMP/eof_n.out"
printf '' | "$TMP/io_m" > "$TMP/eof_m.out"
cmp "$TMP/eof_n.out" "$TMP/uno.esp" || fallo "EOF normal"
cmp "$TMP/eof_m.out" "$TMP/uno.esp" || fallo "EOF --mas-uno"

# mover un cero no se lleva por delante lo que se puso antes
printf '%s' '>+++<>>>>[-]+[<<<<>>>[-]+++<<<[->+>>+<<<]>>>[-<<<+>>>]<<<+>>>>-]<<<<.>.>.>.>.' > "$TMP/cero_m.bf"
"$BF2C" "$TMP/cero_m.bf" > "$TMP/cero_m.c"
cc -O2 -o "$TMP/cero_m" "$TMP/cero_m.c"
[ "$("$TMP/cero_m" | od -An -tx1 | tr -d ' \n')" = "0403000000" ] || fallo "mover un cero"

# Bucle desequilibrado (puntero p) y bucle lineal/clear
printf '+>+[>]+.<.' > "$TMP/p.bf"
"$BF2C" --mas-uno "$TMP/p.bf" > "$TMP/p.c"
grep -q 'uint64_t \*p = tape;' "$TMP/p.c" || fallo "no usa puntero p"
cc -O2 -o "$TMP/p" "$TMP/p.c"
[ "$("$TMP/p" | od -An -tx1 | tr -d ' \n')" = "0101" ] || fallo "salida bucle dinamico"
printf '+++++[-].' > "$TMP/lin.bf"
"$BF2C" --mas-uno "$TMP/lin.bf" > "$TMP/lin.c"
cc -O2 -o "$TMP/lin" "$TMP/lin.c"
printf '\000' > "$TMP/cero.esp"
"$TMP/lin" > "$TMP/lin.out"
cmp "$TMP/lin.out" "$TMP/cero.esp" || fallo "clear [-]"

# --- bf2c: intrincados IDX/DYN/ARIT (fixtures generados con indice.py/inflate.py) ---
probar_bf() {
    nombre=$1
    esperado=$2
    "$BF2C" --mas-uno "$RAIZ/c/pruebas/$nombre.bf" > "$TMP/$nombre.c"
    cc -O2 -o "$TMP/$nombre" "$TMP/$nombre.c"
    "$TMP/$nombre" > "$TMP/$nombre.out"
    printf '%s' "$esperado" > "$TMP/$nombre.esp"
    cmp "$TMP/$nombre.out" "$TMP/$nombre.esp" || {
        echo "salida de $nombre:" >&2
        od -An -tx1 "$TMP/$nombre.out" >&2
        fallo "intrincado $nombre"
    }
}
probar_bf idx_lectura_i A
probar_bf idx_escritura_i A
probar_bf idx_lectura_d B
probar_bf idx_escritura_d B
sin_bucles() {
    if grep -q 'while (tape\[\|while (p\[' "$TMP/$1.c"; then fallo "$1 no reconocido"; fi
}
probar_bf dyn_lectura A; sin_bucles dyn_lectura
probar_bf dyn_escritura C; sin_bucles dyn_escritura
probar_bf dyn_lectura_izq A; sin_bucles dyn_lectura_izq
probar_bf dyn_escritura_izq C; sin_bucles dyn_escritura_izq
# saltos largos de generador/salto.py
probar_bf salto BC; sin_bucles salto
# aritmética de generador/arit_puro.py: Brainfuck estándar, reconocido entero
for caso in "arit_div =" "arit_menor 1" "arit_resta A" "arit_baja @3" "arit_sube A" "arit_mul_q16 A" \
        "arit_igual 10" "arit_igual_k 10"; do
    probar_bf ${caso% *} "${caso#* }"
    sin_bucles ${caso% *}
done

# Lectura indexada de cobertura.idx_get y carga de la entrada: mismo resultado
# que un intérprete estándar, y reconocidas (sin bucles de puntero).
"$BF2C" "$RAIZ/c/pruebas/idx_lectura_d_fin.bf" > "$TMP/fin.c"
grep -q '(void)tape;' "$TMP/fin.c" || fallo "idx_get no reconocido"
cc -O2 -o "$TMP/fin" "$TMP/fin.c"
[ "$("$TMP/fin" | od -An -tx1 | tr -d ' \n')" = "4400000000" ] || fallo "idx_get"
"$BF2C" "$RAIZ/c/pruebas/carga_entrada.bf" > "$TMP/carga.c"
grep -q 'q_++' "$TMP/carga.c" || fallo "carga no reconocida"
cc -O2 -o "$TMP/carga" "$TMP/carga.c"
[ "$(printf 'HOLA' | "$TMP/carga" | od -An -tx1 | tr -d ' \n')" = "484f01" ] || fallo "carga"

# Guardar en fila los n octetos que vienen: de una vez y hasta donde haya.
"$BF2C" "$RAIZ/c/pruebas/tira.bf" > "$TMP/tira.c"
grep -q 'bf_tira(&' "$TMP/tira.c" || fallo "tira no reconocida"
cc -O2 -o "$TMP/tira" "$TMP/tira.c"
[ "$(printf '\004ABCDE' | "$TMP/tira" | od -An -tx1 | tr -d ' \n')" = "06444142434400000045" ] || fallo "tira"
[ "$(printf '\004AB' | "$TMP/tira" | od -An -tx1 | tr -d ' \n')" = "06004142000000000000" ] || fallo "tira a medias"

# --- dividir: C mediano con funciones y puntero p ---
bloque_abs='+++++[>+++++++++++++<-]>.'
bloque_p='+++++[>+++++++++++++<-]>.+[>]+.'
: > "$TMP/abs.bf"
: > "$TMP/p_big.bf"
i=0
while [ "$i" -lt 220 ]; do
    printf '%s' "$bloque_abs" >> "$TMP/abs.bf"
    printf '%s' "$bloque_p" >> "$TMP/p_big.bf"
    i=$((i + 1))
done
"$BF2C" --mas-uno "$TMP/abs.bf" > "$TMP/abs.c"
"$BF2C" --mas-uno "$TMP/p_big.bf" > "$TMP/p_big.c"

for caso in abs p_big; do
    cc -O2 -o "$TMP/${caso}_mono" "$TMP/$caso.c"
    "$TMP/${caso}_mono" > "$TMP/${caso}_mono.out"
    dir="$TMP/${caso}_build"
    "$DIV" --dir "$dir" --unidad-bytes 2000 "$TMP/$caso.c" > "$TMP/${caso}_div.log"
    for f in comun.h main.c Makefile unidades.txt; do
        [ -f "$dir/$f" ] || fallo "dividir no escribe $f en $caso"
    done
    grep -q '^SALIDA ?= lector_fast$' "$dir/Makefile" || fallo "Makefile sin SALIDA"
    grep -q '^CC ?= cc$' "$dir/Makefile" || fallo "Makefile sin CC"
    grep -q '^CFLAGS ?= -O2 -Wall -Wextra$' "$dir/Makefile" || fallo "Makefile sin CFLAGS"
    grep -q '^OBJ = main.o u_' "$dir/Makefile" || fallo "Makefile sin main.o u_*"
    make -C "$dir" -j2 CC="$CC" CFLAGS='-O2 -Wall -Wextra' SALIDA="$TMP/${caso}_dir" > /dev/null
    "$TMP/${caso}_dir" > "$TMP/${caso}_dir.out"
    cmp "$TMP/${caso}_mono.out" "$TMP/${caso}_dir.out" || fallo "salida dividida $caso"
done
[ "$(grep -c 'uint64_t \*f_' "$TMP/p_big_build"/u_*.c | awk -F: '{s+=$2} END{print s}')" -gt 0 ] \
    || fallo "p_big no genero funciones con puntero"

# --por-funcion, una unidad por helper; y limpieza de unidades viejas
"$DIV" --dir "$TMP/p_big_build" --unidad-bytes 2000 --por-funcion "$TMP/p_big.c" > /dev/null
: > "$TMP/p_big_build/u_99999.c"
: > "$TMP/p_big_build/u_99999.o"
"$DIV" --dir "$TMP/p_big_build" --unidad-bytes 2000 "$TMP/p_big.c" > /dev/null
[ ! -e "$TMP/p_big_build/u_99999.c" ] || fallo "no borra unidad vieja .c"
[ ! -e "$TMP/p_big_build/u_99999.o" ] || fallo "no borra unidad vieja .o"
n_unidades=$(wc -l < "$TMP/p_big_build/unidades.txt" | tr -d ' ')
primera_u=$(sed -n '1p' "$TMP/p_big_build/unidades.txt" | sed 's/\.c$/.o/')
grep -q "$primera_u" "$TMP/p_big_build/Makefile" \
    || fallo "Makefile no coincide con unidades.txt"
[ "$n_unidades" -ge 1 ] || fallo "unidades.txt vacio"

# Modo de un solo fichero
"$DIV" "$TMP/abs.c" "$TMP/abs_uno.c" > /dev/null
cc -O2 -o "$TMP/abs_uno" "$TMP/abs_uno.c"
"$TMP/abs_uno" > "$TMP/abs_uno.out"
cmp "$TMP/abs_mono.out" "$TMP/abs_uno.out" || fallo "modo un solo fichero"

echo "OK: pruebas de c/bf2c.c y c/dividir.c"
