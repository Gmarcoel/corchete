#!/bin/sh
# Construye Corchete: monta el Brainfuck desde los trozos verificados, lo
# traduce a C, lo trocea en cubos y compila el motor rápido y el host.
set -eu
cd "$(dirname "$0")"

CC=${CC:-cc}
JOBS=${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || nproc 2>/dev/null || echo 4)}
CFLAGS=${CFLAGS:--O2 -w}
CFLAGS_MAIN=${CFLAGS_MAIN:--O2 -w}
HOST_CFLAGS=${HOST_CFLAGS:-$CFLAGS}
BUILD=${BUILD:-build_cache}

log() { printf '==> %s\n' "$*"; }

if command -v sha256sum >/dev/null 2>&1; then
    hash_de() { sha256sum "$1" | cut -d' ' -f1; }
elif command -v shasum >/dev/null 2>&1; then
    hash_de() { shasum -a 256 "$1" | cut -d' ' -f1; }
else
    echo "falta sha256sum o shasum" >&2
    exit 1
fi

HASH_BF=$(cut -d' ' -f1 lector.bf.sha256)
TOTAL_BF=$(awk '!/^#/ && NF { s += $2 } END { print s + 0 }' lector.bf.d/partes.sha256)
necesita_montar=1
if [ -s lector.bf ] && [ "$(wc -c < lector.bf | tr -d ' ')" = "$TOTAL_BF" ] \
        && [ "$(hash_de lector.bf)" = "$HASH_BF" ]; then
    necesita_montar=0
fi
if [ "$necesita_montar" -eq 1 ]; then
    log "montando y verificando lector.bf desde lector.bf.d"
    tmp=lector.bf.tmp
    rm -f "$tmp"
    : > "$tmp"
    suma=0
    while read -r h bytes ruta; do
        case "$h" in ''|'#'*) continue ;; esac
        if [ -z "$bytes" ] || [ -z "$ruta" ] || [ ! -f "$ruta" ] \
                || [ "$(wc -c < "$ruta" | tr -d ' ')" != "$bytes" ] \
                || [ "$(hash_de "$ruta")" != "$h" ]; then
            rm -f "$tmp"
            echo "trozo inválido en lector.bf.d: $ruta" >&2
            exit 1
        fi
        cat "$ruta" >> "$tmp"
        suma=$((suma + bytes))
    done < lector.bf.d/partes.sha256
    if [ "$TOTAL_BF" -le 0 ] || [ "$suma" -ne "$TOTAL_BF" ] \
            || [ "$(hash_de "$tmp")" != "$HASH_BF" ]; then
        rm -f "$tmp"
        echo "lector.bf ensamblado no coincide con su SHA-256" >&2
        exit 1
    fi
    mv -f "$tmp" lector.bf
fi

if [ ! -x bf2c ] || [ c/bf2c.c -nt bf2c ]; then
    log "compilando bf2c"
    "$CC" -O3 -w -o bf2c c/bf2c.c
fi
if [ ! -x dividir ] || [ c/dividir.c -nt dividir ]; then
    log "compilando dividir"
    "$CC" -O3 -w -o dividir c/dividir.c
fi

if [ ! -s lector.c ] || [ lector.bf -nt lector.c ] || [ bf2c -nt lector.c ]; then
    log "traduciendo Brainfuck a C (un par de minutos)"
    ./bf2c --mas-uno --solo8 lector.bf > lector.c.tmp
    mv -f lector.c.tmp lector.c
fi

log "troceando en cubos"
./dividir --dir "$BUILD" --buckets 2048 lector.c

log "compilando el motor (make -j$JOBS)"
make -s -C "$BUILD" -j"$JOBS" CC="$CC" CFLAGS="$CFLAGS" \
     CFLAGS_MAIN="$CFLAGS_MAIN" SALIDA="$PWD/lector_fast"

log "compilando el host"
# shellcheck disable=SC2086
"$CC" $HOST_CFLAGS -pthread -o lector-fast host.c

log "listo: ./lector-fast (host) y ./lector_fast (motor)"
echo "prueba: ./lector-fast documento.pdf 1000 salida 1"
