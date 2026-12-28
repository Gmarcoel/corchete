/* dividir.c: trocea el C de bf2c en funciones y unidades (portacion C de
 * dividir.py). Solo usa libc/POSIX basica.
 *
 * Modos:
 *   dividir ENTRADA.c SALIDA.c          (un solo C con funciones estaticas)
 *   dividir --dir DIR [--unidad-bytes N] [--por-funcion] ENTRADA.c
 *   dividir --dir DIR --buckets N ENTRADA.c
 *
 * En el modo --dir escribe comun.h, main.c, u_NNNNN.c, Makefile y
 * unidades.txt, igual que dividir.py, y solo reescribe cada fichero si
 * cambia (compilacion incremental).  Con --buckets reparte los helpers
 * unicos (deduplicados por hash de su cuerpo) en N cubos estables por
 * contenido: u_BBBBB.c, y make solo recompila los cubos afectados.
 * El Makefile admite CFLAGS_MAIN para compilar main.c con otro nivel.
 *
 * Optimizado para C enormes: la entrada se mapea en solo lectura, las
 * sentencias son vistas (no copias), los cuerpos de los helpers se guardan
 * en un fichero temporal secuencial y los prototipos usan epocas en vez de
 * calloc por unidad. El formato de salida y la semantica son identicos.
 */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/mman.h>
#include <dirent.h>
#include <unistd.h>

#define LIMITE_BLOQUE 12000
#define UMBRAL_BUCLE 3000
#define LIT_LEN(s) (sizeof(s) - 1)

static void *xmalloc(size_t n) {
    void *p = malloc(n ? n : 1);
    if (!p) { fprintf(stderr, "dividir: sin memoria (%zu bytes)\n", n); exit(1); }
    return p;
}

static void *xrealloc(void *p, size_t n) {
    void *q = realloc(p, n ? n : 1);
    if (!q) { fprintf(stderr, "dividir: sin memoria (%zu bytes)\n", n); exit(1); }
    return q;
}

/* --- cadenas dinamicas ---------------------------------------------------- */

typedef struct {
    char *p;
    size_t n, cap;
} Str;

static void str_init(Str *s) {
    s->p = NULL;
    s->n = s->cap = 0;
}

/* reserva exacta cuando ya se sabe el tamano total */
static void str_inicia_cap(Str *s, size_t total) {
    s->n = 0;
    if (total) {
        s->p = xmalloc(total + 1);
        s->cap = total + 1;
        s->p[0] = '\0';
    } else {
        s->p = NULL;
        s->cap = 0;
    }
}

static void str_reserva(Str *s, size_t extra) {
    size_t need = s->n + extra + 1;
    if (need <= s->cap) return;
    size_t cap = s->cap ? s->cap : 64;
    while (cap < need) cap *= 2;
    s->p = xrealloc(s->p, cap);
    s->cap = cap;
}

static void str_add_mem(Str *s, const char *p, size_t n) {
    if (!n) return;
    str_reserva(s, n);
    memcpy(s->p + s->n, p, n);
    s->n += n;
    s->p[s->n] = '\0';
}

static void str_add_c(Str *s, char c) {
    str_reserva(s, 1);
    s->p[s->n++] = c;
    s->p[s->n] = '\0';
}

static void str_addz(Str *s, const char *z) {
    str_add_mem(s, z, strlen(z));
}

static void str_free(Str *s) {
    free(s->p);
    s->p = NULL;
    s->n = s->cap = 0;
}

/* --- vistas, sentencias y helpers ----------------------------------------- */

typedef struct {
    const char *p;
    size_t n;
} Slice;

typedef struct {
    Slice *v;
    size_t n, cap;
} SliceVec;

static void slicevec_push(SliceVec *sv, const char *p, size_t n) {
    if (sv->n == sv->cap) {
        sv->cap = sv->cap ? sv->cap * 2 : 32;
        sv->v = xrealloc(sv->v, sv->cap * sizeof *sv->v);
    }
    sv->v[sv->n].p = p;
    sv->v[sv->n].n = n;
    sv->n++;
}

static void slicevec_free(SliceVec *sv) {
    free(sv->v);
    sv->v = NULL;
    sv->n = sv->cap = 0;
}

#define TF_CALC 1u
#define TF_PELIGRO 2u
#define TF_DECL 4u

typedef struct {
    const char *p;
    size_t n;
    char *own;      /* solo si es una cadena construida por nosotros */
    uint8_t flags;
} Text;

static Text text_view(const char *p, size_t n) {
    Text t;
    t.p = p;
    t.n = n;
    t.own = NULL;
    t.flags = 0;
    return t;
}

static Text text_own(char *p, size_t n) {
    Text t;
    t.p = p;
    t.n = n;
    t.own = p;
    t.flags = 0;
    return t;
}

static void text_free(Text *t) {
    free(t->own);
    t->own = NULL;
    t->p = NULL;
    t->n = 0;
    t->flags = 0;
}

typedef struct {
    char nombre[32];
    uint64_t off;
    size_t len;
    uint64_t hash;
} Helper;

typedef struct {
    int has_p;
    int cache;
    size_t buckets;
    Helper *helpers;
    size_t n_helpers, cap_helpers;
    size_t counter;
    int spool_fd;
    uint64_t spool_pos;     /* posicion logica de escritura */
    uint64_t spool_leido;   /* posicion de lectura secuencial */
    size_t spool_bn;
    char *spool_buf;
    uint32_t *visto;
    size_t cap_visto;
    uint32_t epoca;
} Divisor;

/* --- utilidades de espacio y palabras ------------------------------------- */

static const unsigned char TABLA_ESPACIO[256] = {
    [' '] = 1, ['\t'] = 1, ['\n'] = 1,
    ['\r'] = 1, ['\v'] = 1, ['\f'] = 1
};

static const unsigned char TABLA_PALABRA[256] = {
    ['a'] = 1, ['b'] = 1, ['c'] = 1, ['d'] = 1, ['e'] = 1, ['f'] = 1,
    ['g'] = 1, ['h'] = 1, ['i'] = 1, ['j'] = 1, ['k'] = 1, ['l'] = 1,
    ['m'] = 1, ['n'] = 1, ['o'] = 1, ['p'] = 1, ['q'] = 1, ['r'] = 1,
    ['s'] = 1, ['t'] = 1, ['u'] = 1, ['v'] = 1, ['w'] = 1, ['x'] = 1,
    ['y'] = 1, ['z'] = 1,
    ['A'] = 1, ['B'] = 1, ['C'] = 1, ['D'] = 1, ['E'] = 1, ['F'] = 1,
    ['G'] = 1, ['H'] = 1, ['I'] = 1, ['J'] = 1, ['K'] = 1, ['L'] = 1,
    ['M'] = 1, ['N'] = 1, ['O'] = 1, ['P'] = 1, ['Q'] = 1, ['R'] = 1,
    ['S'] = 1, ['T'] = 1, ['U'] = 1, ['V'] = 1, ['W'] = 1, ['X'] = 1,
    ['Y'] = 1, ['Z'] = 1,
    ['0'] = 1, ['1'] = 1, ['2'] = 1, ['3'] = 1, ['4'] = 1,
    ['5'] = 1, ['6'] = 1, ['7'] = 1, ['8'] = 1, ['9'] = 1,
    ['_'] = 1
};

static inline int es_espacio(unsigned char c) {
    return TABLA_ESPACIO[c];
}

static inline int es_palabra(unsigned char c) {
    return TABLA_PALABRA[c];
}

static size_t recorta_izq(const char *p, size_t n) {
    size_t i = 0;
    while (i < n && es_espacio((unsigned char)p[i])) i++;
    return i;
}

static size_t recorta_der(const char *p, size_t n) {
    while (n > 0 && es_espacio((unsigned char)p[n - 1])) n--;
    return n;
}

static void add_recortado(SliceVec *sv, const char *p, size_t n) {
    size_t a = recorta_izq(p, n);
    size_t b = recorta_der(p + a, n - a) + a;
    if (b > a) slicevec_push(sv, p + a, b - a);
}

static int empieza_con(const char *p, size_t n, const char *pref) {
    size_t m = strlen(pref);
    return n >= m && memcmp(p, pref, m) == 0;
}

static int contiene_palabra(const char *p, size_t n, const char *w) {
    size_t m = strlen(w);
    if (m > n || m == 0) return 0;
    size_t limite = n - m + 1;
    size_t i = 0;
    while (i < limite) {
        const char *q = memchr(p + i, w[0], limite - i);
        if (!q) return 0;
        size_t j = (size_t)(q - p);
        if (memcmp(p + j, w, m) == 0 &&
            (j == 0 || !es_palabra((unsigned char)p[j - 1])) &&
            (j + m == n || !es_palabra((unsigned char)p[j + m])))
            return 1;
        i = j + 1;
    }
    return 0;
}

static int tiene_peligro(const char *p, size_t n) {
    return contiene_palabra(p, n, "break") ||
           contiene_palabra(p, n, "continue");
}

static int coincide_clave(const char *q, size_t rem, const char *clave,
                          size_t m) {
    if (m > rem || memcmp(q, clave, m) != 0) return 0;
    return rem == m || !es_palabra((unsigned char)q[m]);
}

/* re.match(r'^\s*(?:uint64_t|int64_t|int|unsigned|size_t|char|long)\b', s) */
static int match_decl(const char *p, size_t n) {
    size_t i = 0;
    while (i < n && es_espacio((unsigned char)p[i])) i++;
    if (i >= n) return 0;
    const char *q = p + i;
    size_t rem = n - i;
    switch (q[0]) {
    case 'u':
        return coincide_clave(q, rem, "uint64_t", 8) ||
               coincide_clave(q, rem, "unsigned", 8);
    case 'i':
        return coincide_clave(q, rem, "int64_t", 7) ||
               coincide_clave(q, rem, "int", 3);
    case 's':
        return coincide_clave(q, rem, "size_t", 6);
    case 'c':
        return coincide_clave(q, rem, "char", 4);
    case 'l':
        return coincide_clave(q, rem, "long", 4);
    default:
        return 0;
    }
}

/* re.search(r'\buint64_t\s*\*\s*p\b', texto) */
static int buscar_uint64_p(const char *p, size_t n) {
    const char *clave = "uint64_t";
    size_t m = 8;
    if (m > n) return 0;
    size_t limite = n - m + 1;
    size_t i = 0;
    while (i < limite) {
        const char *q = memchr(p + i, 'u', limite - i);
        if (!q) return 0;
        size_t j = (size_t)(q - p);
        if (memcmp(p + j, clave, m) == 0) {
            if (!(j > 0 && es_palabra((unsigned char)p[j - 1]))) {
                size_t k = j + m;
                while (k < n && es_espacio((unsigned char)p[k])) k++;
                if (k < n && p[k] == '*') {
                    k++;
                    while (k < n && es_espacio((unsigned char)p[k])) k++;
                    if (k < n && p[k] == 'p') {
                        k++;
                        if (!(k < n && es_palabra((unsigned char)p[k])))
                            return 1;
                    }
                }
            }
        }
        i = j + 1;
    }
    return 0;
}

/* re.match(r'uint64_t\s*\*\s*p\b', s) anclado al inicio */
static int match_uint64_p_inicio(const char *p, size_t n) {
    if (n < 8 || memcmp(p, "uint64_t", 8) != 0) return 0;
    size_t k = 8;
    while (k < n && es_espacio((unsigned char)p[k])) k++;
    if (k >= n || p[k] != '*') return 0;
    k++;
    while (k < n && es_espacio((unsigned char)p[k])) k++;
    if (k >= n || p[k] != 'p') return 0;
    k++;
    if (k < n && es_palabra((unsigned char)p[k])) return 0;
    return 1;
}

/* re.match(r'(?:static\s+)?int\s+in_byte\s*\(', ls) */
static int match_in_byte(const char *p, size_t n) {
    size_t i = 0;
    if (n >= 6 && memcmp(p, "static", 6) == 0) {
        size_t k = 6;
        if (k < n && es_espacio((unsigned char)p[k])) {
            while (k < n && es_espacio((unsigned char)p[k])) k++;
            i = k;
        }
    }
    if (i + 3 > n || memcmp(p + i, "int", 3) != 0) return 0;
    size_t k = i + 3;
    if (k >= n || !es_espacio((unsigned char)p[k])) return 0;
    while (k < n && es_espacio((unsigned char)p[k])) k++;
    if (k + 7 > n || memcmp(p + k, "in_byte", 7) != 0) return 0;
    k += 7;
    while (k < n && es_espacio((unsigned char)p[k])) k++;
    return k < n && p[k] == '(';
}

/* re.search(r'static\s+uint64_t\s+tape\s*\[TAPE\]\s*;', line) */
static int tiene_tape(const char *p, size_t n) {
    size_t i = 0;
    while (i + 6 <= n) {
        const char *q = memchr(p + i, 's', n - i - 6 + 1);
        if (!q) return 0;
        i = (size_t)(q - p);
        if (memcmp(p + i, "static", 6) == 0) {
            size_t k = i + 6;
            if (k < n && es_espacio((unsigned char)p[k])) {
                while (k < n && es_espacio((unsigned char)p[k])) k++;
                if (k + 8 <= n && memcmp(p + k, "uint64_t", 8) == 0) {
                    k += 8;
                    if (k < n && es_espacio((unsigned char)p[k])) {
                        while (k < n && es_espacio((unsigned char)p[k])) k++;
                        if (k + 4 <= n && memcmp(p + k, "tape", 4) == 0) {
                            k += 4;
                            while (k < n && es_espacio((unsigned char)p[k])) k++;
                            if (k + 6 <= n && memcmp(p + k, "[TAPE]", 6) == 0) {
                                k += 6;
                                while (k < n && es_espacio((unsigned char)p[k])) k++;
                                if (k < n && p[k] == ';') return 1;
                            }
                        }
                    }
                }
            }
        }
        i++;
    }
    return 0;
}

/* --- busqueda de delimitadores y split_stmts ------------------------------ */

#define SWAR_UNO 0x0101010101010101ULL
#define SWAR_ALT 0x8080808080808080ULL

static inline uint64_t swar_ceros(uint64_t x) {
    return (x - SWAR_UNO) & ~x & SWAR_ALT;
}

static size_t buscar_delim(const char *p, size_t i, size_t n) {
    while (i + 8 <= n) {
        uint64_t x;
        memcpy(&x, p + i, 8);
        uint64_t m = swar_ceros(x ^ (SWAR_UNO * (uint64_t)'(')) |
                     swar_ceros(x ^ (SWAR_UNO * (uint64_t)')')) |
                     swar_ceros(x ^ (SWAR_UNO * (uint64_t)'{')) |
                     swar_ceros(x ^ (SWAR_UNO * (uint64_t)'}')) |
                     swar_ceros(x ^ (SWAR_UNO * (uint64_t)';'));
        if (m) {
            return i + (size_t)(__builtin_ctzll(m) >> 3);
        }
        i += 8;
    }
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        if (c == '(' || c == ')' || c == '{' || c == '}' || c == ';')
            return i;
        i++;
    }
    return n;
}

static size_t buscar_llave(const char *p, size_t i, size_t n) {
    while (i + 8 <= n) {
        uint64_t x;
        memcpy(&x, p + i, 8);
        uint64_t m = swar_ceros(x ^ (SWAR_UNO * (uint64_t)'{')) |
                     swar_ceros(x ^ (SWAR_UNO * (uint64_t)'}'));
        if (m) return i + (size_t)(__builtin_ctzll(m) >> 3);
        i += 8;
    }
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        if (c == '{' || c == '}') return i;
        i++;
    }
    return n;
}

/* Mapa de llaves de main_body: posicion de '{' -> posicion de su '}'.
 * Permite saltar los bloques enteros al trocear, en vez de recorrerlos una
 * vez por cada nivel de anidamiento. Solo se usa si main_body cabe en 32
 * bits (si no, se vuelve al recorrido lineal de siempre). */
typedef struct {
    uint32_t key;
    uint32_t match;
} BraceEntry;

#define SIN_LLAVE UINT32_MAX

static BraceEntry *g_mapa = NULL;
static size_t g_mapa_cap = 0, g_mapa_n = 0;
static const char *g_base = NULL;
static size_t g_len = 0;
static int g_mapa_activo = 0;

static inline uint32_t mapa_mezcla(uint32_t x) {
    x ^= x >> 16;
    x *= 0x7feb352dU;
    x ^= x >> 15;
    x *= 0x846ca68bU;
    x ^= x >> 16;
    return x;
}

static size_t mapa_slot(const BraceEntry *tab, size_t cap, uint32_t key) {
    size_t m = cap - 1;
    size_t i = (size_t)mapa_mezcla(key) & m;
    while (tab[i].key != SIN_LLAVE && tab[i].key != key) i = (i + 1) & m;
    return i;
}

static void mapa_rehash(size_t nueva_cap) {
    BraceEntry *nov = xmalloc(nueva_cap * sizeof *nov);
    memset(nov, 0xFF, nueva_cap * sizeof *nov);
    for (size_t i = 0; i < g_mapa_cap; i++) {
        if (g_mapa[i].key == SIN_LLAVE) continue;
        size_t s = mapa_slot(nov, nueva_cap, g_mapa[i].key);
        nov[s] = g_mapa[i];
    }
    free(g_mapa);
    g_mapa = nov;
    g_mapa_cap = nueva_cap;
}

static void mapa_inserta(uint32_t key) {
    if (g_mapa_n * 4 >= g_mapa_cap * 3)
        mapa_rehash(g_mapa_cap ? g_mapa_cap * 2 : 1024);
    size_t s = mapa_slot(g_mapa, g_mapa_cap, key);
    if (g_mapa[s].key == SIN_LLAVE) {
        g_mapa[s].key = key;
        g_mapa[s].match = SIN_LLAVE;
        g_mapa_n++;
    }
}

static void mapa_cierra(uint32_t key, uint32_t match) {
    size_t s = mapa_slot(g_mapa, g_mapa_cap, key);
    if (g_mapa[s].key == key) g_mapa[s].match = match;
}

static uint32_t mapa_busca(uint32_t key) {
    if (!g_mapa) return SIN_LLAVE;
    size_t s = mapa_slot(g_mapa, g_mapa_cap, key);
    if (g_mapa[s].key == key) return g_mapa[s].match;
    return SIN_LLAVE;
}

static void construir_mapa_llaves(const char *base, size_t len) {
    g_mapa_activo = 0;
    if (len == 0 || len >= (size_t)SIN_LLAVE) return;
    g_base = base;
    g_len = len;
    g_mapa_n = 0;
    uint32_t *pila = NULL;
    size_t npila = 0, cappila = 0;
    size_t i = 0;
    while (i < len) {
        size_t j = buscar_llave(base, i, len);
        if (j >= len) break;
        if (base[j] == '{') {
            uint32_t pos = (uint32_t)j;
            mapa_inserta(pos);
            if (npila == cappila) {
                cappila = cappila ? cappila * 2 : 64;
                pila = xrealloc(pila, cappila * sizeof *pila);
            }
            pila[npila++] = pos;
        } else if (npila > 0) {
            uint32_t op = pila[--npila];
            mapa_cierra(op, (uint32_t)j);
        }
        i = j + 1;
    }
    free(pila);
    g_mapa_activo = 1;
}

static void liberar_mapa_llaves(void) {
    free(g_mapa);
    g_mapa = NULL;
    g_mapa_cap = 0;
    g_mapa_n = 0;
    g_mapa_activo = 0;
}

static SliceVec split_stmts(const char *code, size_t n) {
    SliceVec sv = {NULL, 0, 0};
    size_t cur = 0, pos = 0;
    int paren = 0, brace = 0;
    uintptr_t dir_code = (uintptr_t)code;
    uintptr_t dir_base = (uintptr_t)g_base;
    int usar_mapa = g_mapa_activo && dir_code >= dir_base &&
                    dir_code + n <= dir_base + g_len;
    size_t rel_base = usar_mapa ? (size_t)(dir_code - dir_base) : 0;
    while (pos < n) {
        size_t i = buscar_delim(code, pos, n);
        if (i >= n) break;
        char c = code[i];
        if (usar_mapa && brace == 0) {
            if (c == '(') {
                paren++;
                pos = i + 1;
                continue;
            }
            if (c == ')') {
                if (paren) paren--;
                pos = i + 1;
                continue;
            }
            if (c == '{') {
                if (paren == 0) {
                    uint32_t match = mapa_busca((uint32_t)(rel_base + i));
                    if (match == SIN_LLAVE ||
                        (size_t)match < rel_base ||
                        (size_t)match >= rel_base + n) {
                        pos = n;
                        break;
                    }
                    size_t k = (size_t)match - rel_base + 1;
                    while (k < n && es_espacio((unsigned char)code[k])) k++;
                    if (k < n && code[k] == ';') k++;
                    add_recortado(&sv, code + cur, k - cur);
                    cur = k;
                    pos = k;
                } else {
                    pos = i + 1;
                }
                continue;
            }
            if (c == ';') {
                if (paren == 0) {
                    add_recortado(&sv, code + cur, (i + 1) - cur);
                    cur = i + 1;
                    pos = cur;
                } else {
                    pos = i + 1;
                }
                continue;
            }
            pos = i + 1;
            continue;
        }
        pos = i + 1;
        if (brace > 0) {
            if (c == '{') brace++;
            else if (c == '}') {
                brace--;
                if (brace == 0) {
                    size_t k = pos;
                    while (k < n && es_espacio((unsigned char)code[k])) k++;
                    if (k < n && code[k] == ';') {
                        k++;
                        pos = k;
                    }
                    add_recortado(&sv, code + cur, k - cur);
                    cur = k;
                }
            }
            continue;
        }
        if (c == '(') {
            paren++;
        } else if (c == ')') {
            if (paren) paren--;
        } else if (c == '{') {
            if (paren == 0) brace = 1;
        } else if (c == ';') {
            if (paren == 0) {
                add_recortado(&sv, code + cur, (i + 1) - cur);
                cur = pos;
            }
        }
    }
    add_recortado(&sv, code + cur, n - cur);
    return sv;
}

/* --- parse_while ---------------------------------------------------------- */

typedef struct {
    size_t cond_off, cond_len;
    size_t body_off, body_len;
    size_t tail_off, tail_len;
} WhileInfo;

static int parse_while(const char *st, size_t n, WhileInfo *w) {
    if (n < 5 || memcmp(st, "while", 5) != 0) return 0;
    size_t k = 5;
    if (k < n && (es_palabra((unsigned char)st[k]))) return 0;
    while (k < n && es_espacio((unsigned char)st[k])) k++;
    if (k >= n || st[k] != '(') return 0;
    int d = 0;
    size_t j = k;
    while (j < n) {
        char ch = st[j];
        if (ch == '(') d++;
        else if (ch == ')') {
            d--;
            if (d == 0) break;
        }
        j++;
    }
    if (j >= n) return 0;
    size_t cond_off = k + 1;
    size_t cond_len = j - (k + 1);
    size_t k2 = j + 1;
    while (k2 < n && es_espacio((unsigned char)st[k2])) k2++;
    if (k2 >= n || st[k2] != '{') return 0;
    size_t j2 = n;
    while (j2 > 0 && st[j2 - 1] != '}') j2--;
    if (j2 == 0) return 0;
    j2--; /* indice del ultimo '}' */
    if (j2 <= k2) return 0;
    size_t body_off = k2 + 1;
    size_t body_len = j2 - (k2 + 1);
    size_t ta = j2 + 1;
    size_t tb = n;
    ta = ta + recorta_izq(st + ta, tb - ta);
    tb = recorta_der(st + ta, tb - ta) + ta;
    w->cond_off = cond_off;
    w->cond_len = cond_len;
    w->body_off = body_off;
    w->body_len = body_len;
    w->tail_off = ta;
    w->tail_len = tb > ta ? tb - ta : 0;
    return 1;
}

/* --- spool de helpers ----------------------------------------------------- */

static void spool_error_escritura(void) {
    fprintf(stderr, "dividir: error escribiendo temporal: %s\n", strerror(errno));
    exit(1);
}

static void spool_error_lectura(void) {
    fprintf(stderr, "dividir: error leyendo temporal: %s\n", strerror(errno));
    exit(1);
}

static void divisor_prepara_spool(Divisor *d) {
    const char *tmp = getenv("TMPDIR");
    if (!tmp || !*tmp) tmp = "/tmp";
    size_t l = strlen(tmp);
    char *ruta = xmalloc(l + 40);
    snprintf(ruta, l + 40, "%s/dividir_spool_XXXXXX", tmp);
    int fd = mkstemp(ruta);
    if (fd < 0) {
        fprintf(stderr, "dividir: no se puede crear temporal: %s\n",
                strerror(errno));
        free(ruta);
        exit(1);
    }
    unlink(ruta);
    free(ruta);
    d->spool_fd = fd;
    d->spool_pos = 0;
    d->spool_leido = 0;
    d->spool_bn = 0;
    d->spool_buf = xmalloc(1u << 20);
}

static void spool_flush(Divisor *d) {
    size_t off = 0;
    while (off < d->spool_bn) {
        ssize_t w = write(d->spool_fd, d->spool_buf + off, d->spool_bn - off);
        if (w < 0) {
            if (errno == EINTR) continue;
            spool_error_escritura();
        }
        off += (size_t)w;
    }
    d->spool_bn = 0;
}

static void spool_escribe(Divisor *d, const char *p, size_t n) {
    if (!n) return;
    const size_t BUF = 1u << 20;
    if (n >= BUF) {
        spool_flush(d);
        size_t off = 0;
        while (off < n) {
            size_t want = n - off;
            if (want > (1u << 30)) want = 1u << 30;
            ssize_t w = write(d->spool_fd, p + off, want);
            if (w < 0) {
                if (errno == EINTR) continue;
                spool_error_escritura();
            }
            off += (size_t)w;
        }
        d->spool_pos += n;
        return;
    }
    if (d->spool_bn + n > BUF) spool_flush(d);
    memcpy(d->spool_buf + d->spool_bn, p, n);
    d->spool_bn += n;
    d->spool_pos += n;
}

static size_t divisor_abre(Divisor *d) {
    if (d->n_helpers == d->cap_helpers) {
        d->cap_helpers = d->cap_helpers ? d->cap_helpers * 2 : 64;
        d->helpers = xrealloc(d->helpers,
                              d->cap_helpers * sizeof *d->helpers);
    }
    size_t idx = d->n_helpers++;
    Helper *h = &d->helpers[idx];
    h->off = d->spool_pos;
    h->len = 0;
    h->hash = 1469598103934665603ULL;
    if (d->cache) {
        h->nombre[0] = '\0';
    } else {
        d->counter++;
        snprintf(h->nombre, sizeof h->nombre, "f_%zu", d->counter);
    }
    return idx;
}

static void divisor_escribe_a(Divisor *d, size_t idx, const char *p,
                              size_t n) {
    if (!n) return;
    spool_escribe(d, p, n);
    d->helpers[idx].len += n;
    if (d->cache) {
        uint64_t h = d->helpers[idx].hash;
        for (size_t i = 0; i < n; i++) {
            h ^= (unsigned char)p[i];
            h *= 1099511628211ULL;
        }
        d->helpers[idx].hash = h;
    }
}

static const char *divisor_cierra(Divisor *d, size_t idx) {
    Helper *h = &d->helpers[idx];
    if (!d->cache) return h->nombre;
    if (!h->nombre[0]) {
        uint64_t hh = h->hash;
        hh ^= (uint64_t)h->len * 0x9e3779b97f4a7c15ULL;
        hh ^= hh >> 33;
        hh *= 0xff51afd7ed558ccdULL;
        hh ^= hh >> 33;
        hh *= 0xc4ceb9fe1a85ec53ULL;
        hh ^= hh >> 33;
        snprintf(h->nombre, sizeof h->nombre, "f_%016llx",
                 (unsigned long long)hh);
    }
    return h->nombre;
}

static void spool_preparar_lectura(Divisor *d) {
    spool_flush(d);
    if (lseek(d->spool_fd, 0, SEEK_SET) < 0) spool_error_lectura();
    d->spool_leido = 0;
}

static void spool_leer_bytes(Divisor *d, uint64_t off, char *dest, size_t n) {
    if (d->spool_leido != off) {
        if (lseek(d->spool_fd, (off_t)off, SEEK_SET) < 0)
            spool_error_lectura();
        d->spool_leido = off;
    }
    size_t got = 0;
    while (got < n) {
        size_t want = n - got;
        if (want > (16u << 20)) want = 16u << 20;
        ssize_t r = read(d->spool_fd, dest + got, want);
        if (r < 0) {
            if (errno == EINTR) continue;
            spool_error_lectura();
        }
        if (r == 0) {
            fprintf(stderr, "dividir: temporal truncado\n");
            exit(1);
        }
        got += (size_t)r;
    }
    d->spool_leido = off + n;
}

static void divisor_cierra_spool(Divisor *d) {
    if (d->spool_fd >= 0) {
        close(d->spool_fd);
        d->spool_fd = -1;
    }
    free(d->spool_buf);
    d->spool_buf = NULL;
    d->spool_bn = 0;
}

/* --- divisor / procesa_bloque --------------------------------------------- */

static Text procesa_bloque(Divisor *d, const char *code, size_t len,
                           int permitir_split);

typedef struct {
    size_t lo, hi;
} Chunk;

typedef struct {
    Chunk *v;
    size_t n, cap;
} ChunkVec;

static void chunk_push(ChunkVec *cv, size_t lo, size_t hi) {
    if (cv->n == cv->cap) {
        cv->cap = cv->cap ? cv->cap * 2 : 16;
        cv->v = xrealloc(cv->v, cv->cap * sizeof *cv->v);
    }
    cv->v[cv->n].lo = lo;
    cv->v[cv->n].hi = hi;
    cv->n++;
}

static void anadir_llamada(Str *s, int has_p, const char *nombre) {
    if (has_p) {
        str_addz(s, "p = ");
        str_addz(s, nombre);
        str_addz(s, "(p);");
    } else {
        str_addz(s, nombre);
        str_addz(s, "();");
    }
}

static unsigned flags_texto(Text *t) {
    if (!(t->flags & TF_CALC)) {
        unsigned f = TF_CALC;
        if (tiene_peligro(t->p, t->n)) f |= TF_PELIGRO;
        if (match_decl(t->p, t->n)) f |= TF_DECL;
        t->flags = (uint8_t)f;
    }
    return t->flags;
}

static Text unir_salida(Text *out, size_t n) {
    size_t total = 0;
    for (size_t i = 0; i < n; i++) total += out[i].n;
    if (n) total += n - 1;
    Str res;
    str_inicia_cap(&res, total);
    for (size_t i = 0; i < n; i++) {
        if (i) str_add_c(&res, '\n');
        str_add_mem(&res, out[i].p, out[i].n);
    }
    for (size_t i = 0; i < n; i++) text_free(&out[i]);
    return text_own(res.p, res.n);
}

static Text procesa_slices(Divisor *d, const Slice *entrada, size_t nin,
                           int permitir_split) {
    Text *out = nin ? xmalloc(nin * sizeof *out) : NULL;
    for (size_t i = 0; i < nin; i++) {
        Text s = text_view(entrada[i].p, entrada[i].n);
        WhileInfo w;
        if (parse_while(s.p, s.n, &w)) {
            if (w.body_len > UMBRAL_BUCLE) {
                Text nb = procesa_bloque(d, s.p + w.body_off, w.body_len, 1);
                Str nuevo;
                size_t total = LIT_LEN("while (") + w.cond_len +
                               LIT_LEN(") {\n") + nb.n +
                               LIT_LEN("\n}") + w.tail_len;
                str_inicia_cap(&nuevo, total);
                str_add_mem(&nuevo, "while (", LIT_LEN("while ("));
                str_add_mem(&nuevo, s.p + w.cond_off, w.cond_len);
                str_add_mem(&nuevo, ") {\n", LIT_LEN(") {\n"));
                str_add_mem(&nuevo, nb.p, nb.n);
                str_add_mem(&nuevo, "\n}", LIT_LEN("\n}"));
                if (w.tail_len)
                    str_add_mem(&nuevo, s.p + w.tail_off, w.tail_len);
                text_free(&nb);
                out[i] = text_own(nuevo.p, nuevo.n);
            } else {
                out[i] = s;
            }
        } else if (s.n >= 2 && s.p[0] == '{' && s.p[s.n - 1] == '}') {
            size_t decl_len = s.n - 1;
            if (decl_len > 199) decl_len = 199;
            unsigned f = flags_texto(&s);
            if (s.n > UMBRAL_BUCLE &&
                !match_decl(s.p + 1, decl_len) &&
                !(f & TF_PELIGRO)) {
                Text nb = procesa_bloque(d, s.p + 1, s.n - 2, 1);
                Str nuevo;
                size_t total = LIT_LEN("{\n") + nb.n + LIT_LEN("\n}");
                str_inicia_cap(&nuevo, total);
                str_add_mem(&nuevo, "{\n", LIT_LEN("{\n"));
                str_add_mem(&nuevo, nb.p, nb.n);
                str_add_mem(&nuevo, "\n}", LIT_LEN("\n}"));
                text_free(&nb);
                out[i] = text_own(nuevo.p, nuevo.n);
            } else {
                out[i] = s;
            }
        } else {
            out[i] = s;
        }
    }

    if (!permitir_split) {
        Text res = unir_salida(out, nin);
        free(out);
        return res;
    }
    size_t total = 0;
    for (size_t i = 0; i < nin; i++) total += out[i].n;
    if (nin) total += nin - 1;
    if (total <= LIMITE_BLOQUE) {
        Text res = unir_salida(out, nin);
        free(out);
        return res;
    }

    ChunkVec cv = {NULL, 0, 0};
    size_t cur_lo = 0, cur_hi = 0, cur_len = 0;
    int hay = 0;
    for (size_t i = 0; i < nin; i++) {
        Text *s = &out[i];
        unsigned f = flags_texto(s);
        if ((f & (TF_PELIGRO | TF_DECL)) != 0) {
            if (hay) {
                chunk_push(&cv, cur_lo, cur_hi);
                hay = 0;
                cur_len = 0;
            }
            chunk_push(&cv, i, i + 1);
            continue;
        }
        if (hay && cur_len + s->n + 1 > LIMITE_BLOQUE) {
            chunk_push(&cv, cur_lo, cur_hi);
            hay = 0;
            cur_len = 0;
        }
        if (!hay) {
            cur_lo = i;
            cur_hi = i + 1;
            hay = 1;
        } else {
            cur_hi = i + 1;
        }
        cur_len += s->n + 1;
    }
    if (hay) chunk_push(&cv, cur_lo, cur_hi);

    Str res;
    str_init(&res);
    int primera = 1;
    for (size_t c = 0; c < cv.n; c++) {
        size_t lo = cv.v[c].lo, hi = cv.v[c].hi;
        size_t cnt = hi - lo;
        int directo = 0;
        if (cnt == 1) {
            Text *s = &out[lo];
            unsigned f = flags_texto(s);
            if (s->n <= 300 || (f & (TF_PELIGRO | TF_DECL)) != 0)
                directo = 1;
        }
        if (!primera) str_add_c(&res, '\n');
        primera = 0;
        if (directo) {
            str_add_mem(&res, out[lo].p, out[lo].n);
        } else {
            size_t idx_h = divisor_abre(d);
            for (size_t j = lo; j < hi; j++) {
                if (j > lo) divisor_escribe_a(d, idx_h, "\n", 1);
                divisor_escribe_a(d, idx_h, out[j].p, out[j].n);
            }
            const char *nom_h = divisor_cierra(d, idx_h);
            anadir_llamada(&res, d->has_p, nom_h);
        }
    }
    free(cv.v);
    for (size_t i = 0; i < nin; i++) text_free(&out[i]);
    free(out);
    return text_own(res.p, res.n);
}

static Text procesa_bloque(Divisor *d, const char *code, size_t len,
                           int permitir_split) {
    SliceVec sv = split_stmts(code, len);
    Text res = procesa_slices(d, sv.v, sv.n, permitir_split);
    slicevec_free(&sv);
    return res;
}

/* --- prototipos usados ---------------------------------------------------- */

static int cmp_nombres(const void *a, const void *b) {
    const char *x = *(const char *const *)a;
    const char *y = *(const char *const *)b;
    return strcmp(x, y);
}

static int es_hex16(const char *p, size_t n, size_t i) {
    if (i + 16 > n) return 0;
    for (size_t k = 0; k < 16; k++) {
        unsigned char c = (unsigned char)p[i + k];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    return 1;
}

static int cmp_nombre18(const void *a, const void *b) {
    const char *x = *(const char *const *)a;
    const char *y = *(const char *const *)b;
    return memcmp(x, y, 18);
}

static Str protos_cache(const char *texto, size_t len, int has_p) {
    Str res;
    str_init(&res);
    const char **vistos = NULL;
    size_t nv = 0, cv = 0;
    size_t i = 0;
    while (i + 18 < len) {
        const char *q = memchr(texto + i, 'f', len - i - 18);
        if (!q) break;
        i = (size_t)(q - texto);
        if (texto[i + 1] == '_' &&
            (i == 0 || !es_palabra((unsigned char)texto[i - 1])) &&
            es_hex16(texto, len, i + 2) &&
            !es_palabra((unsigned char)texto[i + 18])) {
            size_t w = i + 18;
            while (w < len && es_espacio((unsigned char)texto[w])) w++;
            if (w < len && texto[w] == '(') {
                if (nv == cv) {
                    cv = cv ? cv * 2 : 16;
                    vistos = xrealloc(vistos, cv * sizeof *vistos);
                }
                vistos[nv++] = texto + i;
            }
            i += 18;
            continue;
        }
        i++;
    }
    if (nv > 1) qsort(vistos, nv, sizeof *vistos, cmp_nombre18);
    size_t nu = 0;
    for (size_t k = 0; k < nv; k++) {
        if (nu > 0 && memcmp(vistos[nu - 1], vistos[k], 18) == 0) continue;
        vistos[nu++] = vistos[k];
    }
    for (size_t k = 0; k < nu; k++) {
        char nom[19];
        memcpy(nom, vistos[k], 18);
        nom[18] = '\0';
        if (has_p) {
            str_addz(&res, "uint64_t *");
            str_addz(&res, nom);
            str_addz(&res, "(uint64_t *p);\n");
        } else {
            str_addz(&res, "void ");
            str_addz(&res, nom);
            str_addz(&res, "(void);\n");
        }
    }
    free(vistos);
    return res;
}

static Str protos_usados(Divisor *d, const char *texto, size_t len) {
    if (d->cache) return protos_cache(texto, len, d->has_p);
    Str res;
    str_init(&res);
    size_t H = d->n_helpers;
    if (!H) return res;
    if (H > d->cap_visto) {
        size_t viejo = d->cap_visto;
        d->visto = xrealloc(d->visto, H * sizeof *d->visto);
        memset(d->visto + viejo, 0, (H - viejo) * sizeof *d->visto);
        d->cap_visto = H;
    }
    uint32_t ep = ++d->epoca;
    if (ep == 0) {
        memset(d->visto, 0, H * sizeof *d->visto);
        ep = ++d->epoca;
    }
    uint32_t *visto = d->visto;
    char **nombres = NULL;
    size_t nn = 0, cap = 0;
    size_t i = 0;
    while (i + 2 < len) {
        const char *q = memchr(texto + i, 'f', len - i - 2);
        if (!q) break;
        i = (size_t)(q - texto);
        if (texto[i + 1] == '_' &&
            (i == 0 || !es_palabra((unsigned char)texto[i - 1]))) {
            size_t k = i + 2;
            if (k < len && texto[k] >= '0' && texto[k] <= '9') {
                size_t ini_d = k;
                uint64_t id = 0;
                int desborda = 0;
                while (k < len && texto[k] >= '0' && texto[k] <= '9') {
                    unsigned dig = (unsigned)(texto[k] - '0');
                    if (id > (UINT64_MAX - dig) / 10) desborda = 1;
                    else id = id * 10 + dig;
                    k++;
                }
                size_t end_d = k;
                size_t w = k;
                while (w < len && es_espacio((unsigned char)texto[w])) w++;
                if (w < len && texto[w] == '(' && ini_d < end_d) {
                    if (!desborda && id >= 1 && id <= H) {
                        const char *nom = d->helpers[id - 1].nombre;
                        size_t ln = strlen(nom);
                        if (ln == end_d - i &&
                            memcmp(nom, texto + i, ln) == 0) {
                            if (visto[id - 1] != ep) {
                                visto[id - 1] = ep;
                                if (nn == cap) {
                                    cap = cap ? cap * 2 : 16;
                                    nombres = xrealloc(nombres,
                                        cap * sizeof *nombres);
                                }
                                nombres[nn++] = d->helpers[id - 1].nombre;
                            }
                        }
                    }
                    i = end_d;
                    continue;
                }
            }
        }
        i++;
    }
    if (nn > 1) qsort(nombres, nn, sizeof *nombres, cmp_nombres);
    for (size_t k = 0; k < nn; k++) {
        if (d->has_p) {
            str_addz(&res, "uint64_t *");
            str_addz(&res, nombres[k]);
            str_addz(&res, "(uint64_t *p);\n");
        } else {
            str_addz(&res, "void ");
            str_addz(&res, nombres[k]);
            str_addz(&res, "(void);\n");
        }
    }
    free(nombres);
    return res;
}

/* --- separar_cabecera ----------------------------------------------------- */

typedef struct {
    const char *p;
    size_t n;
} Linea;

static Str separar_cabecera(const char *header, size_t len, Str *mainpre_out) {
    Linea *lineas = NULL;
    size_t nlineas = 0, cap = 0;
    size_t pos = 0;
    while (pos < len) {
        size_t end = pos;
        while (end < len) {
            unsigned char c = (unsigned char)header[end];
            if (c == '\n' || c == '\r' || c == '\v' || c == '\f') break;
            end++;
        }
        if (end < len) {
            if (header[end] == '\r' && end + 1 < len && header[end + 1] == '\n')
                end += 2;
            else
                end += 1;
        }
        if (nlineas == cap) {
            cap = cap ? cap * 2 : 32;
            lineas = xrealloc(lineas, cap * sizeof *lineas);
        }
        lineas[nlineas].p = header + pos;
        lineas[nlineas].n = end - pos;
        nlineas++;
        pos = end;
    }
    Str comun, mainpre;
    str_init(&comun);
    str_init(&mainpre);
    size_t i = 0;
    while (i < nlineas) {
        const char *line = lineas[i].p;
        size_t ln = lineas[i].n;
        size_t a = recorta_izq(line, ln);
        size_t b = recorta_der(line + a, ln - a) + a;
        const char *ls = line + a;
        size_t lsn = b > a ? b - a : 0;
        if (match_in_byte(ls, lsn)) {
            /* bloque hasta que se cierren las llaves */
            size_t inicio = i;
            size_t j = i;
            int d = 0;
            for (size_t k = 0; k < lineas[j].n; k++) {
                if (lineas[j].p[k] == '{') d++;
                else if (lineas[j].p[k] == '}') d--;
            }
            j++;
            while (j < nlineas && d > 0) {
                for (size_t k = 0; k < lineas[j].n; k++) {
                    if (lineas[j].p[k] == '{') d++;
                    else if (lineas[j].p[k] == '}') d--;
                }
                j++;
            }
            /* concatenar lineas[inicio..j) */
            Str bloque;
            str_init(&bloque);
            for (size_t q = inicio; q < j; q++)
                str_add_mem(&bloque, lineas[q].p, lineas[q].n);
            str_addz(&comun, "int in_byte(void);\n");
            /* re.sub(r'^(\s*)static\s+', r'\1', txt, count=1) */
            size_t q = 0;
            while (q < bloque.n && es_espacio((unsigned char)bloque.p[q])) q++;
            size_t r = q;
            if (r + 6 <= bloque.n && memcmp(bloque.p + r, "static", 6) == 0) {
                size_t s = r + 6;
                if (s < bloque.n && es_espacio((unsigned char)bloque.p[s])) {
                    while (s < bloque.n && es_espacio((unsigned char)bloque.p[s]))
                        s++;
                    Str txt;
                    str_init(&txt);
                    str_add_mem(&txt, bloque.p, r);       /* espacios iniciales */
                    str_add_mem(&txt, bloque.p + s, bloque.n - s);
                    str_free(&bloque);
                    bloque = txt;
                }
            }
            str_add_mem(&mainpre, bloque.p, bloque.n);
            str_free(&bloque);
            i = j;
            continue;
        }
        i++;
        if (lsn > 0 && ls[0] == '#') {
            str_add_mem(&comun, line, ln);
        } else if (tiene_tape(line, ln)) {
            str_addz(&comun, "extern uint64_t tape[TAPE];\n");
            str_addz(&mainpre, "uint64_t tape[TAPE];\n");
        } else if (empieza_con(ls, lsn, "static unsigned char in_buf") ||
                   empieza_con(ls, lsn, "static size_t in_pos")) {
            str_add_mem(&mainpre, line, ln);
        } else if (empieza_con(ls, lsn, "/*") ||
                   empieza_con(ls, lsn, "//")) {
            str_add_mem(&comun, line, ln);
        } else if (lsn == 0) {
            continue;
        } else {
            str_add_mem(&mainpre, line, ln);
        }
    }
    free(lineas);
    *mainpre_out = mainpre;
    return comun;
}

/* --- ficheros ------------------------------------------------------------- */

typedef struct {
    const char *p;
    size_t n;
} Entrada;

static Entrada leer_fichero(const char *ruta) {
    int fd = open(ruta, O_RDONLY);
    if (fd < 0) {
        fprintf(stderr, "dividir: no se puede abrir %s: %s\n", ruta,
                strerror(errno));
        exit(1);
    }
    struct stat st;
    if (fstat(fd, &st) != 0) {
        fprintf(stderr, "dividir: error leyendo %s\n", ruta);
        exit(1);
    }
    Entrada e;
    e.p = "";
    e.n = 0;
    if (st.st_size > 0) {
        size_t n = (size_t)st.st_size;
        void *m = mmap(NULL, n, PROT_READ, MAP_PRIVATE, fd, 0);
        if (m == MAP_FAILED) {
            fprintf(stderr, "dividir: error leyendo %s\n", ruta);
            exit(1);
        }
        e.p = (const char *)m;
        e.n = n;
        int adv = madvise(m, n, MADV_SEQUENTIAL);
        (void)adv;
    }
    close(fd);
    return e;
}

static void cerrar_entrada(Entrada *e) {
    if (e->n) {
        munmap((void *)e->p, e->n);
        e->p = "";
        e->n = 0;
    }
}

static size_t buscar_mem(const char *p, size_t n, const char *aguja,
                         size_t m) {
    if (m == 0) return p ? 0 : (size_t)-1;
    if (m > n) return (size_t)-1;
    size_t limite = n - m + 1;
    size_t i = 0;
    while (i < limite) {
        const char *q = memchr(p + i, aguja[0], limite - i);
        if (!q) return (size_t)-1;
        size_t j = (size_t)(q - p);
        if (memcmp(p + j, aguja, m) == 0) return j;
        i = j + 1;
    }
    return (size_t)-1;
}

static int escribir_si_cambia(const char *dir, const char *nombre,
                              const char *datos, size_t n) {
    size_t dl = strlen(dir), nl = strlen(nombre);
    char *ruta = xmalloc(dl + nl + 2);
    sprintf(ruta, "%s/%s", dir, nombre);
    int igual = 0;
    int comparar = 1;
    struct stat st;
    if (stat(ruta, &st) == 0 && S_ISREG(st.st_mode) &&
        (uint64_t)st.st_size != (uint64_t)n)
        comparar = 0;
    FILE *f = NULL;
    if (comparar) {
        f = fopen(ruta, "rb");
        if (f) {
            char buf[65536];
            size_t leido = 0;
            int ok = 1;
            while (ok) {
                size_t r = fread(buf, 1, sizeof buf, f);
                if (r == 0) break;
                if (leido + r > n || memcmp(buf, datos + leido, r) != 0) {
                    ok = 0;
                    break;
                }
                leido += r;
            }
            if (ok && !ferror(f) && leido == n) igual = 1;
            fclose(f);
        }
    }
    if (!igual) {
        f = fopen(ruta, "wb");
        if (!f) {
            fprintf(stderr, "dividir: no se puede escribir %s: %s\n", ruta,
                    strerror(errno));
            exit(1);
        }
        if (n && fwrite(datos, 1, n, f) != n) {
            fprintf(stderr, "dividir: error escribiendo %s\n", ruta);
            exit(1);
        }
        if (fclose(f) != 0) {
            fprintf(stderr, "dividir: error cerrando %s\n", ruta);
            exit(1);
        }
    }
    free(ruta);
    return !igual;
}

static int mkdir_p(const char *path) {
    char *tmp = xmalloc(strlen(path) + 1);
    strcpy(tmp, path);
    size_t len = strlen(tmp);
    if (len > 1 && tmp[len - 1] == '/') tmp[len - 1] = '\0';
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0777) != 0 && errno != EEXIST) {
                free(tmp);
                return -1;
            }
            *p = '/';
        }
    }
    if (mkdir(tmp, 0777) != 0 && errno != EEXIST) {
        free(tmp);
        return -1;
    }
    free(tmp);
    return 0;
}

/* --- definiciones de helpers ---------------------------------------------- */

#define DEF_STATIC "static "
#define DEF_P_PRE "uint64_t *"
#define DEF_P_ABRE "(uint64_t *p) {\n"
#define DEF_P_CIERRA "\nreturn p;\n}\n"
#define DEF_V_PRE "void "
#define DEF_V_ABRE "(void) {\n"
#define DEF_V_CIERRA "\n}\n"

static size_t tam_definicion(const Helper *h, int has_p, int exportada) {
    size_t t = exportada ? 0 : LIT_LEN(DEF_STATIC);
    size_t ln = strlen(h->nombre);
    if (has_p)
        t += LIT_LEN(DEF_P_PRE) + ln + LIT_LEN(DEF_P_ABRE) + h->len +
             LIT_LEN(DEF_P_CIERRA);
    else
        t += LIT_LEN(DEF_V_PRE) + ln + LIT_LEN(DEF_V_ABRE) + h->len +
             LIT_LEN(DEF_V_CIERRA);
    return t;
}

typedef struct {
    FILE *f;
    const char *ruta;
    size_t total;
} Escritor;

static void esc_mem(Escritor *e, const char *p, size_t n) {
    if (n && fwrite(p, 1, n, e->f) != n) {
        fprintf(stderr, "dividir: error escribiendo %s\n", e->ruta);
        exit(1);
    }
    e->total += n;
}

static void esc_str(Escritor *e, const char *s) {
    esc_mem(e, s, strlen(s));
}

static void spool_a_escritor(Divisor *d, const Helper *h, Escritor *e) {
    char buf[1 << 16];
    uint64_t off = h->off;
    size_t rest = h->len;
    while (rest) {
        size_t n = rest < sizeof buf ? rest : sizeof buf;
        spool_leer_bytes(d, off, buf, n);
        esc_mem(e, buf, n);
        off += n;
        rest -= n;
    }
}

typedef struct {
    uint64_t hash;
    const char *nombre;
    size_t idx;
    size_t bucket;
} Uniq;

static int cmp_uniq_hash(const void *a, const void *b) {
    const Uniq *x = a, *y = b;
    if (x->hash < y->hash) return -1;
    if (x->hash > y->hash) return 1;
    if (x->idx < y->idx) return -1;
    if (x->idx > y->idx) return 1;
    return 0;
}

static int cmp_uniq_bucket(const void *a, const void *b) {
    const Uniq *x = a, *y = b;
    if (x->bucket < y->bucket) return -1;
    if (x->bucket > y->bucket) return 1;
    return memcmp(x->nombre, y->nombre, 18);
}

/* --- principal ------------------------------------------------------------ */

int main(int argc, char **argv) {
    const char *dir_salida = NULL;
    long long unidad_bytes = 250000;
    long long buckets = 0;
    int por_funcion = 0;
    const char *pos[4];
    int npos = 0;
    for (int i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (strcmp(a, "--dir") == 0) {
            i++;
            if (i >= argc) {
                fprintf(stderr, "falta directorio tras --dir\n");
                return 2;
            }
            dir_salida = argv[i];
        } else if (strcmp(a, "--unidad-bytes") == 0) {
            i++;
            if (i >= argc) {
                fprintf(stderr, "falta valor tras --unidad-bytes\n");
                return 2;
            }
            char *fin = NULL;
            errno = 0;
            unidad_bytes = strtoll(argv[i], &fin, 10);
            if (errno || !fin || *fin != '\0') {
                fprintf(stderr, "valor invalido para --unidad-bytes: %s\n", argv[i]);
                return 2;
            }
        } else if (strcmp(a, "--buckets") == 0) {
            i++;
            if (i >= argc) {
                fprintf(stderr, "falta valor tras --buckets\n");
                return 2;
            }
            char *fin = NULL;
            errno = 0;
            buckets = strtoll(argv[i], &fin, 10);
            if (errno || !fin || *fin != '\0' || buckets < 1 || buckets > 99999) {
                fprintf(stderr, "valor invalido para --buckets: %s\n", argv[i]);
                return 2;
            }
        } else if (strcmp(a, "--por-funcion") == 0) {
            por_funcion = 1;
        } else if (a[0] == '-') {
            fprintf(stderr, "opcion desconocida: %s\n", a);
            return 2;
        } else {
            if (npos >= 4) {
                fprintf(stderr, "demasiados argumentos\n");
                return 2;
            }
            pos[npos++] = a;
        }
    }
    const char *entrada, *salida = NULL;
    if (dir_salida) {
        if (npos != 1) {
            fprintf(stderr, "uso: dividir --dir DIR [--unidad-bytes N] ENTRADA.c\n");
            return 2;
        }
        entrada = pos[0];
    } else {
        if (npos != 2) {
            fprintf(stderr, "uso: dividir ENTRADA.c SALIDA.c\n"
                            "     dividir --dir DIR [--unidad-bytes N] ENTRADA.c\n");
            return 2;
        }
        entrada = pos[0];
        salida = pos[1];
    }

    Entrada src = leer_fichero(entrada);
    const char *marca = "int main(void) {";
    size_t marca_len = strlen(marca);
    size_t pos_main = buscar_mem(src.p, src.n, marca, marca_len);
    if (pos_main == (size_t)-1) {
        fprintf(stderr, "dividir: no se encuentra 'int main(void) {'\n");
        return 1;
    }
    size_t start = pos_main;
    while (start < src.n && src.p[start] != '{') start++;
    if (start >= src.n) {
        fprintf(stderr, "dividir: main sin llave de apertura\n");
        return 1;
    }
    start++;
    size_t j = start;
    int depth = 0;
    while (j < src.n) {
        char c = src.p[j];
        if (c == '{') depth++;
        else if (c == '}') {
            if (depth == 0) break;
            depth--;
        }
        j++;
    }
    if (j >= src.n) {
        fprintf(stderr, "dividir: main sin llave de cierre\n");
        return 1;
    }
    const char *header = src.p;
    size_t header_len = pos_main;
    const char *main_body = src.p + start;
    size_t main_body_len = j - start;
    const char *after = src.p + j + 1;
    size_t after_len = src.n - (j + 1);

    int has_p = buscar_uint64_p(main_body, main_body_len);
    Divisor div;
    memset(&div, 0, sizeof div);
    div.has_p = has_p;
    if (buckets > 0) {
        if (!dir_salida) {
            fprintf(stderr, "dividir: --buckets exige --dir\n");
            return 2;
        }
        div.cache = 1;
        div.buckets = (size_t)buckets;
    }
    div.spool_fd = -1;
    divisor_prepara_spool(&div);
    construir_mapa_llaves(main_body, main_body_len);

    SliceVec stmts = split_stmts(main_body, main_body_len);
    size_t idx = 0;
    while (idx < stmts.n &&
           (empieza_con(stmts.v[idx].p, stmts.v[idx].n, "setvbuf") ||
            match_uint64_p_inicio(stmts.v[idx].p, stmts.v[idx].n))) {
        idx++;
    }
    size_t end = stmts.n;
    while (end > idx &&
           (empieza_con(stmts.v[end - 1].p, stmts.v[end - 1].n, "return") ||
            empieza_con(stmts.v[end - 1].p, stmts.v[end - 1].n, "(void)p") ||
            empieza_con(stmts.v[end - 1].p, stmts.v[end - 1].n, "(void)tape") ||
            empieza_con(stmts.v[end - 1].p, stmts.v[end - 1].n, "fflush"))) {
        end--;
    }
    Text procesado_mid = procesa_slices(&div,
                                        stmts.v ? stmts.v + idx : NULL,
                                        end - idx, 1);
    liberar_mapa_llaves();

    size_t total_cm = 0;
    for (size_t k = 0; k < idx; k++) {
        total_cm += stmts.v[k].n;
        if (k) total_cm += 1;
    }
    total_cm += 1;
    total_cm += procesado_mid.n;
    total_cm += 1;
    for (size_t k = end; k < stmts.n; k++) {
        total_cm += stmts.v[k].n;
        if (k > end) total_cm += 1;
    }
    Str cuerpo_main;
    str_inicia_cap(&cuerpo_main, total_cm);
    for (size_t k = 0; k < idx; k++) {
        if (k) str_add_c(&cuerpo_main, '\n');
        str_add_mem(&cuerpo_main, stmts.v[k].p, stmts.v[k].n);
    }
    str_add_c(&cuerpo_main, '\n');
    str_add_mem(&cuerpo_main, procesado_mid.p, procesado_mid.n);
    str_add_c(&cuerpo_main, '\n');
    for (size_t k = end; k < stmts.n; k++) {
        if (k > end) str_add_c(&cuerpo_main, '\n');
        str_add_mem(&cuerpo_main, stmts.v[k].p, stmts.v[k].n);
    }
    text_free(&procesado_mid);
    slicevec_free(&stmts);

    /* definicion de un helper */
#define ANADIR_DEFINICION(dest, h, exportada) do { \
        const Helper *_h = (h); \
        if (!(exportada)) str_addz((dest), DEF_STATIC); \
        if (has_p) { \
            str_addz((dest), DEF_P_PRE); \
            str_addz((dest), _h->nombre); \
            str_addz((dest), DEF_P_ABRE); \
            spool_leer_bytes(&div, _h->off, \
                             (dest)->p + (dest)->n, _h->len); \
            (dest)->n += _h->len; \
            (dest)->p[(dest)->n] = '\0'; \
            str_addz((dest), DEF_P_CIERRA); \
        } else { \
            str_addz((dest), DEF_V_PRE); \
            str_addz((dest), _h->nombre); \
            str_addz((dest), DEF_V_ABRE); \
            spool_leer_bytes(&div, _h->off, \
                             (dest)->p + (dest)->n, _h->len); \
            (dest)->n += _h->len; \
            (dest)->p[(dest)->n] = '\0'; \
            str_addz((dest), DEF_V_CIERRA); \
        } \
    } while (0)

    if (!dir_salida) {
        FILE *f = fopen(salida, "wb");
        if (!f) {
            fprintf(stderr, "dividir: no se puede escribir %s: %s\n", salida,
                    strerror(errno));
            return 1;
        }
        char *obuf = xmalloc(1 << 20);
        setvbuf(f, obuf, _IOFBF, 1 << 20);
        Escritor esc;
        esc.f = f;
        esc.ruta = salida;
        esc.total = 0;
        esc_mem(&esc, header, header_len);
        spool_preparar_lectura(&div);
        for (size_t h = 0; h < div.n_helpers; h++) {
            const Helper *hh = &div.helpers[h];
            esc_str(&esc, DEF_STATIC);
            if (has_p) {
                esc_str(&esc, DEF_P_PRE);
                esc_str(&esc, hh->nombre);
                esc_str(&esc, DEF_P_ABRE);
                spool_a_escritor(&div, hh, &esc);
                esc_str(&esc, DEF_P_CIERRA);
            } else {
                esc_str(&esc, DEF_V_PRE);
                esc_str(&esc, hh->nombre);
                esc_str(&esc, DEF_V_ABRE);
                spool_a_escritor(&div, hh, &esc);
                esc_str(&esc, DEF_V_CIERRA);
            }
        }
        esc_str(&esc, "\nint main(void) {\n");
        esc_mem(&esc, cuerpo_main.p, cuerpo_main.n);
        esc_str(&esc, "\n}\n");
        esc_mem(&esc, after, after_len);
        if (fclose(f) != 0) {
            fprintf(stderr, "dividir: error cerrando %s\n", salida);
            free(obuf);
            return 1;
        }
        free(obuf);
        printf("helpers %zu bytes %zu\n", div.n_helpers, esc.total);
        divisor_cierra_spool(&div);
        free(div.visto);
        free(div.helpers);
        cerrar_entrada(&src);
        return 0;
    }

    if (mkdir_p(dir_salida) != 0) {
        fprintf(stderr, "dividir: no se puede crear %s: %s\n", dir_salida,
                strerror(errno));
        return 1;
    }
    Str mainpre;
    Str comun_txt = separar_cabecera(header, header_len, &mainpre);
    Str cabecera;
    str_init(&cabecera);
    str_addz(&cabecera, "#ifndef CORCHETE_COMUN_H\n#define CORCHETE_COMUN_H\n");
    str_add_mem(&cabecera, comun_txt.p, comun_txt.n);
    str_addz(&cabecera, "#endif\n");
    escribir_si_cambia(dir_salida, "comun.h", cabecera.p, cabecera.n);
    str_free(&cabecera);
    str_free(&comun_txt);

    Str proto_main = protos_usados(&div,
                                   cuerpo_main.p ? cuerpo_main.p : "",
                                   cuerpo_main.n);
    const char *inc_linea = "#include \"comun.h\"\n";
    const char *main_abre = "int main(void) {\n";
    size_t mpos = buscar_mem(mainpre.p, mainpre.n, marca, marca_len);
    size_t main_total = LIT_LEN("#include \"comun.h\"\n") + mainpre.n +
                        proto_main.n + LIT_LEN("int main(void) {\n") +
                        cuerpo_main.n + LIT_LEN("\n}\n") + after_len;
    Str main_out;
    str_inicia_cap(&main_out, main_total);
    str_add_mem(&main_out, inc_linea, LIT_LEN("#include \"comun.h\"\n"));
    if (mpos != (size_t)-1) {
        str_add_mem(&main_out, mainpre.p, mpos);
        str_add_mem(&main_out, proto_main.p, proto_main.n);
        str_add_mem(&main_out, mainpre.p + mpos, mainpre.n - mpos);
    } else {
        str_add_mem(&main_out, mainpre.p, mainpre.n);
        str_add_mem(&main_out, proto_main.p, proto_main.n);
    }
    str_add_mem(&main_out, main_abre, LIT_LEN("int main(void) {\n"));
    str_add_mem(&main_out, cuerpo_main.p, cuerpo_main.n);
    str_add_mem(&main_out, "\n}\n", LIT_LEN("\n}\n"));
    str_add_mem(&main_out, after, after_len);
    str_free(&proto_main);
    str_free(&mainpre);
    escribir_si_cambia(dir_salida, "main.c", main_out.p, main_out.n);
    str_free(&main_out);
    str_free(&cuerpo_main);
    cerrar_entrada(&src);

    /* Reparto en cubos por hash de contenido (compilacion incremental). */
    if (div.cache) {
        size_t nh = div.n_helpers;
        Uniq *u = nh ? xmalloc(nh * sizeof *u) : NULL;
        for (size_t h = 0; h < nh; h++) {
            u[h].hash = div.helpers[h].hash;
            u[h].nombre = div.helpers[h].nombre;
            u[h].idx = h;
            u[h].bucket = (size_t)(div.helpers[h].hash % div.buckets);
        }
        /* ordenar por hash para deduplicar */
        if (nh > 1) qsort(u, nh, sizeof *u, cmp_uniq_hash);
        size_t nu = 0;
        for (size_t i = 0; i < nh; i++) {
            if (nu > 0 && u[nu - 1].hash == u[i].hash) continue;
            u[nu++] = u[i];
        }
        /* ordenar por cubo y nombre estable dentro del cubo */
        if (nu > 1) qsort(u, nu, sizeof *u, cmp_uniq_bucket);
        size_t B = div.buckets;
        char *activo = xmalloc(B);
        memset(activo, 0, B);
        Str make_txt;
        str_init(&make_txt);
        str_addz(&make_txt,
                 "CC ?= cc\n"
                 "CFLAGS ?= -O2 -Wall -Wextra\n"
                 "CFLAGS_MAIN ?= $(CFLAGS)\n"
                 "SALIDA ?= lector_fast\n"
                 "OBJ = main.o");
        Str unidades;
        str_init(&unidades);
        int primera_u = 1;
        spool_preparar_lectura(&div);
        size_t pos = 0;
        int err = 0;
        while (pos < nu) {
            size_t bucket = u[pos].bucket;
            size_t fin = pos;
            while (fin < nu && u[fin].bucket == bucket) fin++;
            if (bucket >= B) {
                fprintf(stderr, "dividir: cubo fuera de rango\n");
                err = 1;
                break;
            }
            activo[bucket] = 1;
            char nombre_u[32];
            snprintf(nombre_u, sizeof nombre_u, "u_%05zu.c", bucket);
            size_t defs_total = 0;
            for (size_t k = pos; k < fin; k++)
                defs_total += tam_definicion(&div.helpers[u[k].idx], has_p, 1);
            Str defs;
            str_inicia_cap(&defs, defs_total);
            for (size_t k = pos; k < fin; k++)
                ANADIR_DEFINICION(&defs, &div.helpers[u[k].idx], 1);
            Str protos = protos_usados(&div, defs.p ? defs.p : "", defs.n);
            Str contenido;
            size_t ctotal = LIT_LEN("#include \"comun.h\"\n") + protos.n + defs.n;
            str_inicia_cap(&contenido, ctotal);
            str_add_mem(&contenido, "#include \"comun.h\"\n",
                        LIT_LEN("#include \"comun.h\"\n"));
            str_add_mem(&contenido, protos.p, protos.n);
            str_add_mem(&contenido, defs.p, defs.n);
            (void)escribir_si_cambia(dir_salida, nombre_u,
                                      contenido.p, contenido.n);
            str_free(&contenido);
            str_free(&protos);
            str_free(&defs);
            char nomobj[32];
            snprintf(nomobj, sizeof nomobj, "u_%05zu.o", bucket);
            str_addz(&make_txt, " ");
            str_addz(&make_txt, nomobj);
            if (!primera_u) str_add_c(&unidades, '\n');
            primera_u = 0;
            str_addz(&unidades, nombre_u);
            pos = fin;
        }
        if (!err) {
        str_add_c(&unidades, '\n');
        str_addz(&make_txt,
                 "\nall: $(SALIDA)\n"
                 "$(SALIDA): $(OBJ) Makefile\n"
                 "\t$(CC) $(CFLAGS) $(LDFLAGS) -o \"$(SALIDA)\" $(OBJ)\n"
                 "main.o: main.c comun.h\n"
                 "\t$(CC) $(CFLAGS_MAIN) $(CPPFLAGS) -c $< -o $@\n"
                 "%.o: %.c comun.h\n"
                 "\t$(CC) $(CFLAGS) $(CPPFLAGS) -c $< -o $@\n"
                 ".PHONY: all clean\n"
                 "clean:\n"
                 "\trm -f $(OBJ) \"$(SALIDA)\"\n");
        (void)escribir_si_cambia(dir_salida, "Makefile", make_txt.p, make_txt.n);
        (void)escribir_si_cambia(dir_salida, "unidades.txt", unidades.p, unidades.n);
        }
        str_free(&make_txt);
        str_free(&unidades);
        /* limpiar unidades viejas */
        DIR *dir = opendir(dir_salida);
        if (dir) {
            struct dirent *ent;
            while ((ent = readdir(dir)) != NULL) {
                const char *fn = ent->d_name;
                size_t fl = strlen(fn);
                if (fl != 9 || fn[0] != 'u' || fn[1] != '_' || fn[7] != '.' ||
                    (fn[8] != 'c' && fn[8] != 'o')) continue;
                int digitos_ok = 1;
                size_t idx_u = 0;
                for (int k = 2; k <= 6; k++) {
                    if (fn[k] < '0' || fn[k] > '9') { digitos_ok = 0; break; }
                    idx_u = idx_u * 10 + (size_t)(fn[k] - '0');
                }
                if (!digitos_ok) continue;
                if (idx_u >= B || !activo[idx_u]) {
                    size_t pl = strlen(dir_salida) + fl + 2;
                    char *ruta = xmalloc(pl);
                    sprintf(ruta, "%s/%s", dir_salida, fn);
                    unlink(ruta);
                    free(ruta);
                }
            }
            closedir(dir);
        }
        free(activo);
        free(u);
        divisor_cierra_spool(&div);
        size_t tam_total = 0;
        for (size_t h = 0; h < nh; h++) tam_total += div.helpers[h].len;
        printf("helpers %zu unicos %zu cubos %zu bytes_funciones %zu\n",
               nh, nu, B, tam_total);
        free(div.visto);
        free(div.helpers);
        if (err) return 1;
        return 0;
    }

    /* reparto en grupos */
    typedef struct { size_t lo, hi; } Grupo;
    Grupo *grupos = NULL;
    size_t ngrupos = 0, capgrupos = 0;
#define ANADIR_GRUPO(LO, HI) do { \
        if (ngrupos == capgrupos) { \
            capgrupos = capgrupos ? capgrupos * 2 : 16; \
            grupos = xrealloc(grupos, capgrupos * sizeof *grupos); \
        } \
        grupos[ngrupos].lo = (LO); \
        grupos[ngrupos].hi = (HI); \
        ngrupos++; \
    } while (0)
    if (por_funcion) {
        for (size_t h = 0; h < div.n_helpers; h++) ANADIR_GRUPO(h, h + 1);
    } else {
        size_t cur_lo = 0, cur_hi = 0;
        long long tam = 0;
        for (size_t h = 0; h < div.n_helpers; h++) {
            long long l = (long long)div.helpers[h].len + 120;
            if (cur_hi > cur_lo && tam + l > unidad_bytes) {
                ANADIR_GRUPO(cur_lo, cur_hi);
                cur_lo = cur_hi = 0;
                tam = 0;
            }
            if (cur_hi == cur_lo) {
                cur_lo = h;
                cur_hi = h + 1;
            } else {
                cur_hi = h + 1;
            }
            tam += l;
        }
        if (cur_hi > cur_lo) ANADIR_GRUPO(cur_lo, cur_hi);
    }

    spool_preparar_lectura(&div);
    for (size_t gi = 0; gi < ngrupos; gi++) {
        char nombre_u[32];
        snprintf(nombre_u, sizeof nombre_u, "u_%05zu.c", gi);
        size_t defs_total = 0;
        for (size_t h = grupos[gi].lo; h < grupos[gi].hi; h++)
            defs_total += tam_definicion(&div.helpers[h], has_p, 1);
        Str defs;
        str_inicia_cap(&defs, defs_total);
        for (size_t h = grupos[gi].lo; h < grupos[gi].hi; h++)
            ANADIR_DEFINICION(&defs, &div.helpers[h], 1);
        Str protos = protos_usados(&div, defs.p ? defs.p : "", defs.n);
        Str contenido;
        size_t ctotal = LIT_LEN("#include \"comun.h\"\n") + protos.n + defs.n;
        str_inicia_cap(&contenido, ctotal);
        str_add_mem(&contenido, "#include \"comun.h\"\n",
                    LIT_LEN("#include \"comun.h\"\n"));
        str_add_mem(&contenido, protos.p, protos.n);
        str_add_mem(&contenido, defs.p, defs.n);
        escribir_si_cambia(dir_salida, nombre_u, contenido.p, contenido.n);
        str_free(&contenido);
        str_free(&protos);
        str_free(&defs);
    }
    free(grupos);
    divisor_cierra_spool(&div);

    /* borrar unidades viejas sobrantes */
    DIR *dir = opendir(dir_salida);
    if (dir) {
        struct dirent *ent;
        while ((ent = readdir(dir)) != NULL) {
            const char *fn = ent->d_name;
            size_t fl = strlen(fn);
            if (fl != 9 || fn[0] != 'u' || fn[1] != '_' || fn[7] != '.' ||
                (fn[8] != 'c' && fn[8] != 'o')) continue;
            int digitos_ok = 1;
            size_t idx_u = 0;
            for (int k = 2; k <= 6; k++) {
                if (fn[k] < '0' || fn[k] > '9') { digitos_ok = 0; break; }
                idx_u = idx_u * 10 + (size_t)(fn[k] - '0');
            }
            if (!digitos_ok) continue;
            if (idx_u >= ngrupos) {
                size_t pl = strlen(dir_salida) + fl + 2;
                char *ruta = xmalloc(pl);
                sprintf(ruta, "%s/%s", dir_salida, fn);
                unlink(ruta);
                free(ruta);
            }
        }
        closedir(dir);
    }

    /* Makefile */
    Str make_txt;
    str_init(&make_txt);
    str_addz(&make_txt,
             "CC ?= cc\n"
             "CFLAGS ?= -O2 -Wall -Wextra\n"
             "CFLAGS_MAIN ?= $(CFLAGS)\n"
             "SALIDA ?= lector_fast\n"
             "OBJ = main.o");
    for (size_t gi = 0; gi < ngrupos; gi++) {
        str_addz(&make_txt, " ");
        char nomobj[32];
        snprintf(nomobj, sizeof nomobj, "u_%05zu.o", gi);
        str_addz(&make_txt, nomobj);
    }
    str_addz(&make_txt,
             "\nall: $(SALIDA)\n"
             "$(SALIDA): $(OBJ)\n"
             "\t$(CC) $(CFLAGS) $(LDFLAGS) -o \"$(SALIDA)\" $(OBJ)\n"
             "main.o: main.c comun.h\n"
             "\t$(CC) $(CFLAGS_MAIN) $(CPPFLAGS) -c $< -o $@\n"
             "%.o: %.c comun.h\n"
             "\t$(CC) $(CFLAGS) $(CPPFLAGS) -c $< -o $@\n"
             ".PHONY: all clean\n"
             "clean:\n"
             "\trm -f $(OBJ) \"$(SALIDA)\"\n");
    escribir_si_cambia(dir_salida, "Makefile", make_txt.p, make_txt.n);
    str_free(&make_txt);

    Str unidades;
    str_init(&unidades);
    for (size_t gi = 0; gi < ngrupos; gi++) {
        if (gi) str_add_c(&unidades, '\n');
        char nombre_u[32];
        snprintf(nombre_u, sizeof nombre_u, "u_%05zu.c", gi);
        str_addz(&unidades, nombre_u);
    }
    str_add_c(&unidades, '\n');
    escribir_si_cambia(dir_salida, "unidades.txt", unidades.p, unidades.n);
    str_free(&unidades);

    size_t tam_total = 0;
    for (size_t h = 0; h < div.n_helpers; h++)
        tam_total += div.helpers[h].len;
    printf("helpers %zu unidades %zu bytes_funciones %zu\n",
           div.n_helpers, ngrupos, tam_total);
    free(div.visto);
    free(div.helpers);
    return 0;
}
