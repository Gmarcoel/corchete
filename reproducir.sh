#!/bin/sh
# Regenera lector.bf desde generador/ y comprueba su SHA-256 y tamaño.
# Uso: ./reproducir.sh [ruta_de_salida]   (por defecto lector.bf)
set -eu
cd "$(dirname "$0")"

SALIDA=${1:-lector.bf}
TMP="${SALIDA}.tmp.$$"
trap 'rm -f "$TMP"' EXIT INT TERM

if ! command -v python3 >/dev/null 2>&1; then
    echo "falta python3 (se necesita Python 3.11 o posterior, solo biblioteca estándar)" >&2
    exit 1
fi

HASH_BF=$(cut -d' ' -f1 lector.bf.sha256)
TOTAL_BF=$(awk '!/^#/ && NF { s += $2 } END { print s + 0 }' lector.bf.d/partes.sha256)

printf '==> generando %s desde generador/lector.py (varios minutos)\n' "$SALIDA"
PYTHONDONTWRITEBYTECODE=1 PYTHONHASHSEED=0 python3 generador/lector.py > "$TMP"

if command -v sha256sum >/dev/null 2>&1; then
    H=$(sha256sum "$TMP" | cut -d' ' -f1)
elif command -v shasum >/dev/null 2>&1; then
    H=$(shasum -a 256 "$TMP" | cut -d' ' -f1)
else
    echo "falta sha256sum o shasum" >&2
    exit 1
fi
BYTES=$(wc -c < "$TMP" | tr -d ' ')
if [ "$H" != "$HASH_BF" ] || [ "$BYTES" != "$TOTAL_BF" ]; then
    echo "el lector.bf regenerado no coincide:" >&2
    echo "  obtenido: $H ($BYTES bytes)" >&2
    echo "  esperado: $HASH_BF ($TOTAL_BF bytes)" >&2
    exit 1
fi
mv -f "$TMP" "$SALIDA"
printf '==> ok: %s  %s\n' "$H" "$SALIDA"
