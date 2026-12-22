#!/bin/sh
# Construye Corchete: descomprime el Brainfuck, lo traduce a C, lo trocea en
# cubos y compila el motor rápido y el host de la arena.
set -eu
cd "$(dirname "$0")"

CC=${CC:-cc}
JOBS=${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || nproc 2>/dev/null || echo 4)}
CFLAGS=${CFLAGS:--O2 -w}
CFLAGS_MAIN=${CFLAGS_MAIN:--O2 -w}
HOST_CFLAGS=${HOST_CFLAGS:-$CFLAGS}
BUILD=${BUILD:-build_cache}

log() { printf '==> %s\n' "$*"; }

if [ ! -s lector.bf ] || [ lector.bf.xz -nt lector.bf ]; then
    log "descomprimiendo lector.bf.xz"
    tmp=lector.bf.tmp
    rm -f "$tmp"
    if command -v xz >/dev/null 2>&1; then
        xz -dc lector.bf.xz > "$tmp"
    elif command -v python3 >/dev/null 2>&1; then
        python3 - "$tmp" <<'PY'
import lzma
import sys
with lzma.open("lector.bf.xz", "rb") as f, open(sys.argv[1], "wb") as o:
    while True:
        trozo = f.read(1 << 20)
        if not trozo:
            break
        o.write(trozo)
PY
    else
        echo "falta xz (o python3) para descomprimir lector.bf.xz" >&2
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

if [ ! -s lector.c ] || [ lector.bf -nt lector.c ]; then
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
"$CC" $HOST_CFLAGS -o lector-fast host.c

log "listo: ./lector-fast (host) y ./lector_fast (motor)"
echo "prueba: ./lector-fast documento.pdf 1000 salida 1"
