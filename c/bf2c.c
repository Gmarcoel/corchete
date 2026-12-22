/* bf2c.c: transpilador de Brainfuck a C (portacion C de bf2c.py).
 *
 * Solo usa libc basica. Misma semantica que bf2c.py: tokenizador con
 * reconocimiento de los intrincados IDX de indice.py y de las marcas
 * DYN/ARIT de bf2c.py/indice.py, optimizaciones de pases a punto fijo
 * (fusiones, constantes, bucles lineales, asignaciones muertas) y emision
 * del mismo C (tape absoluto o puntero p, EOF=0; con --mas-uno cada byte
 * de entrada se guarda como byte+1 y EOF=0).
 *
 * Uso: bf2c [--mas-uno] [--solo8] lector.bf > lector.c
 *
 * --solo8 omite la verificacion de 8 bits de los datos de entrada (y el
 * escaneo de marcas que no se usan al compilar lector.bf).
 * BF2C_TIEMPOS=1 imprime tiempos de cada fase por la salida de errores.
 */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <time.h>

#define TAPE (38000000u)
#define MASK (~(uint64_t)0)
#define ITERACIONES_MAX 16

/* --- utilidades de memoria ------------------------------------------------ */

static void *xmalloc(size_t n) {
    void *p = malloc(n ? n : 1);
    if (!p) { fprintf(stderr, "bf2c: sin memoria (%zu bytes)\n", n); exit(1); }
    return p;
}

static void *xcalloc(size_t n, size_t sz) {
    void *p = calloc(n ? n : 1, sz ? sz : 1);
    if (!p) { fprintf(stderr, "bf2c: sin memoria\n"); exit(1); }
    return p;
}

static void *xrealloc(void *p, size_t n) {
    void *q = realloc(p, n ? n : 1);
    if (!q) { fprintf(stderr, "bf2c: sin memoria (%zu bytes)\n", n); exit(1); }
    return q;
}

static void morir(const char *msg) {
    fprintf(stderr, "bf2c: %s\n", msg);
    exit(1);
}

static uint64_t mezcla(uint64_t x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}

/* --- nodos de parseo ------------------------------------------------------ */

enum {
    P_ADD, P_MOVE, P_OUT, P_IN, P_IDX, P_DYN, P_ARIT, P_LOOP
};

typedef struct PNodeVec PNodeVec;

typedef struct PNode {
    uint8_t type;
    uint8_t tipo;      /* IDX: 'L' o 'W' */
    uint8_t lado;      /* IDX: 'I' o 'D' */
    uint8_t balanced;  /* LOOP */
    uint32_t extra;    /* DYN/ARIT: indice en la tabla de extras */
    union {
        int64_t val;        /* ADD/MOVE/IDX K */
        PNodeVec *body;     /* LOOP */
    } u;
} PNode;

/* Los DYN/ARIT son raros y necesitan cuatro enteros; se guardan aparte para
 * que PNode ocupe 16 bytes (importa con cientos de millones de tokens). */
static int64_t (*g_extras)[4];
static size_t g_nextras, g_cap_extras;

static double ahora_t(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + 1e-9 * (double)ts.tv_nsec;
}
static uint32_t guardar_extra(const int64_t vals[4]) {
    if (g_nextras == g_cap_extras) {
        g_cap_extras = g_cap_extras ? g_cap_extras * 2 : 256;
        g_extras = xrealloc(g_extras, g_cap_extras * sizeof *g_extras);
    }
    memcpy(g_extras[g_nextras], vals, 4 * sizeof(int64_t));
    return (uint32_t)g_nextras++;
}

struct PNodeVec {
    PNode *nodes;
    size_t n, cap;
};

static PNodeVec *pvec_nuevo(void) {
    PNodeVec *v = xmalloc(sizeof *v);
    v->nodes = NULL;
    v->n = v->cap = 0;
    return v;
}

static void pvec_push(PNodeVec *v, PNode nd) {
    if (v->n == v->cap) {
        v->cap = v->cap ? v->cap * 2 : 16;
        v->nodes = xrealloc(v->nodes, v->cap * sizeof *v->nodes);
    }
    v->nodes[v->n++] = nd;
}

static void pvec_liberar(PNodeVec *v) {
    if (!v) return;
    free(v->nodes);
    free(v);
}

/* --- parseo en streaming (tokenizador + parser) --------------------------- */

typedef struct {
    PNodeVec **stack;
    size_t depth, cap;
} Parser;

static void parser_init(Parser *ps) {
    ps->cap = 64;
    ps->stack = xmalloc(ps->cap * sizeof *ps->stack);
    ps->stack[0] = pvec_nuevo();
    ps->depth = 1;
}

static void parser_apila(Parser *ps, PNode nd) {
    pvec_push(ps->stack[ps->depth - 1], nd);
}

static void parser_abre(Parser *ps) {
    if (ps->depth == ps->cap) {
        ps->cap *= 2;
        ps->stack = xrealloc(ps->stack, ps->cap * sizeof *ps->stack);
    }
    ps->stack[ps->depth++] = pvec_nuevo();
}

static void parser_cierra(Parser *ps) {
    if (ps->depth == 1) morir("corchete ] sin pareja");
    PNodeVec *body = ps->stack[--ps->depth];
    int bal = 1;
    int64_t delta = 0;
    for (size_t i = 0; i < body->n; i++) {
        PNode *nd = &body->nodes[i];
        if (nd->type == P_MOVE) delta += nd->u.val;
        else if (nd->type == P_LOOP) {
            if (!nd->balanced) bal = 0;
        }
    }
    PNode nd;
    memset(&nd, 0, sizeof nd);
    nd.type = P_LOOP;
    nd.balanced = (uint8_t)(bal && delta == 0);
    nd.u.body = body;
    parser_apila(ps, nd);
}

static void parser_token(Parser *ps, int type, int64_t val) {
    PNode nd;
    memset(&nd, 0, sizeof nd);
    nd.type = (uint8_t)type;
    nd.u.val = val;
    parser_apila(ps, nd);
}

static void parser_idx(Parser *ps, int tipo, int64_t k, int lado) {
    PNode nd;
    memset(&nd, 0, sizeof nd);
    nd.type = P_IDX;
    nd.tipo = (uint8_t)tipo;
    nd.lado = (uint8_t)lado;
    nd.u.val = k;
    parser_apila(ps, nd);
}

static void parser_extra(Parser *ps, int type, const int64_t vals[4]) {
    PNode nd;
    memset(&nd, 0, sizeof nd);
    nd.type = (uint8_t)type;
    nd.extra = guardar_extra(vals);
    parser_apila(ps, nd);
}

/* Tokeniza data[start..end) (ya filtrado a las 8 ordenes) y lo mete en el
 * parser. Equivale a tokenize(data[start:end]) + parse incremental. */
static void tokenizar_rango(const uint8_t *data, size_t start, size_t end,
                            Parser *ps) {
    size_t i = start;
    while (i < end) {
        uint8_t c = data[i];
        if (c == '+' || c == '-') {
            int64_t n = 0;
            while (i < end && (data[i] == '+' || data[i] == '-')) {
                n += (data[i] == '+') ? 1 : -1;
                i++;
            }
            if (n) parser_token(ps, P_ADD, n);
        } else if (c == '>' || c == '<') {
            int64_t n = 0;
            while (i < end && (data[i] == '>' || data[i] == '<')) {
                n += (data[i] == '>') ? 1 : -1;
                i++;
            }
            if (n) parser_token(ps, P_MOVE, n);
        } else if (c == '[') {
            parser_abre(ps);
            i++;
        } else if (c == ']') {
            parser_cierra(ps);
            i++;
        } else if (c == '.') {
            parser_token(ps, P_OUT, 0);
            i++;
        } else { /* ',' */
            parser_token(ps, P_IN, 0);
            i++;
        }
    }
}

/* --- reconocimiento de intrincados ---------------------------------------- */

static const char WALKER_DER[] = "[-[->+<]+>>[->+<]<]";
static const char PREF_MARCA[] = "><><><><><><><><";         /* '><' * 8 */
static const char PREF_CORREDOR[] = "[-[";

#define MARCA_ABRE "><><><><><><><><><><"                    /* '><' * 10 */
#define MARCA_FIN  "<><><><><><><><><><>"                     /* '<>' * 10 */
#define MARCA_ARIT_ABRE "><><><><><><><><+><><><><><><><><"    /* '><'*8 + '+' + '><'*8 */
#define MARCA_ARIT_FIN  "><><><><><><><><><-><><><><><><><><><" /* '><'*9 + '-' + '><'*9 */
#define MARCA_MOV_ABRE  "<>+-<>+-<>+-"                         /* '<>+-'*3 */

#define LARGO_MARCA_ABRE (sizeof(MARCA_ABRE) - 1)
#define LARGO_MARCA_FIN  (sizeof(MARCA_FIN) - 1)
#define LARGO_ARIT_ABRE  (sizeof(MARCA_ARIT_ABRE) - 1)
#define LARGO_ARIT_FIN   (sizeof(MARCA_ARIT_FIN) - 1)
#define LARGO_MOV_ABRE   (sizeof(MARCA_MOV_ABRE) - 1)
#define MARCA_BITS 256

static size_t buscar_bytes(const uint8_t *d, size_t n, const char *pat,
                           size_t plen, size_t start) {
    if (plen == 0) return start <= n ? start : (size_t)-1;
    if (start > n || plen > n - start) return (size_t)-1;
    size_t limite = n - plen;
    const uint8_t *q = d + start;
    const uint8_t *lim = d + limite;
    uint8_t first = (uint8_t)pat[0];
    uint8_t second = (uint8_t)pat[1];
    while (q <= lim) {
        const uint8_t *r = memchr(q, first, (size_t)(lim - q + 1));
        if (!r) return (size_t)-1;
        if (r[1] == second &&
            (plen == 2 || memcmp(r + 2, pat + 2, plen - 2) == 0))
            return (size_t)(r - d);
        q = r + 1;
    }
    return (size_t)-1;
}

static int decodifica_bits(const uint8_t *bits, int64_t vals[4]) {
    for (int v = 0; v < 4; v++) {
        const uint8_t *trozo = bits + v * 64;
        uint32_t x = 0;
        for (int t = 0; t < 64; t += 2) {
            uint8_t a = trozo[t], b = trozo[t + 1];
            if (a == '+' && b == '-') {
                x = (x << 1);
            } else if (a == '-' && b == '+') {
                x = (x << 1) | 1u;
            } else {
                return 0;
            }
        }
        int64_t z = (int64_t)(x >> 1);
        vals[v] = (x & 1u) ? (-z - 1) : z;
    }
    return 1;
}

static int reconocer_arit(const uint8_t *data, size_t n, size_t pos,
                          int64_t vals[4], size_t *fin_out) {
    if (pos + LARGO_ARIT_ABRE > n) return 0;
    if (memcmp(data + pos, MARCA_ARIT_ABRE, LARGO_ARIT_ABRE) != 0) return 0;
    size_t j = pos + LARGO_ARIT_ABRE;
    size_t k = j + MARCA_BITS;
    if (k > n) return 0;
    if (!decodifica_bits(data + j, vals)) return 0;
    size_t fin = buscar_bytes(data, n, MARCA_ARIT_FIN, LARGO_ARIT_FIN, k);
    if (fin == (size_t)-1) return 0;
    *fin_out = fin + LARGO_ARIT_FIN;
    return 1;
}

static int decodifica_bits_val(const uint8_t *bits, int nchars, int64_t *val) {
    uint32_t x = 0;
    for (int t = 0; t < nchars; t += 2) {
        uint8_t a = bits[t], b = bits[t + 1];
        if (a == '+' && b == '-') {
            x = (x << 1);
        } else if (a == '-' && b == '+') {
            x = (x << 1) | 1u;
        } else {
            return 0;
        }
    }
    int64_t z = (int64_t)(x >> 1);
    *val = (x & 1u) ? (-z - 1) : z;
    return 1;
}

static int reconocer_mov(const uint8_t *data, size_t n, size_t pos,
                         int64_t *val_out, size_t *fin_out) {
    if (pos + LARGO_MOV_ABRE + 2 > n) return 0;
    if (memcmp(data + pos, MARCA_MOV_ABRE, LARGO_MOV_ABRE) != 0) return 0;
    size_t j = pos + LARGO_MOV_ABRE;
    int nbits;
    if (data[j] == '+' && data[j + 1] == '-') nbits = 32;
    else if (data[j] == '-' && data[j + 1] == '+') nbits = 64;
    else return 0;
    j += 2;
    size_t k = j + (size_t)nbits;
    if (k > n) return 0;
    if (!decodifica_bits_val(data + j, nbits, val_out)) return 0;
    *fin_out = k;
    return 1;
}

static int reconocer_dyn(const uint8_t *data, size_t n, size_t pos,
                         int64_t vals[4], size_t *fin_out) {
    if (pos + LARGO_MARCA_ABRE > n) return 0;
    if (memcmp(data + pos, MARCA_ABRE, LARGO_MARCA_ABRE) != 0) return 0;
    size_t j = pos + LARGO_MARCA_ABRE;
    size_t k = j + MARCA_BITS;
    if (k > n) return 0;
    if (!decodifica_bits(data + j, vals)) return 0;
    size_t fin = buscar_bytes(data, n, MARCA_FIN, LARGO_MARCA_FIN, k);
    if (fin == (size_t)-1) return 0;
    *fin_out = fin + LARGO_MARCA_FIN;
    return 1;
}

typedef struct {
    const uint8_t *data;
    size_t n, pos;
    int ok, mirror;
} MC;

static uint8_t refleja(uint8_t c, int mirror) {
    if (!mirror) return c;
    if (c == '>') return '<';
    if (c == '<') return '>';
    return c;
}

static void mc_lit(MC *m, const char *s) {
    if (!m->ok) return;
    size_t len = strlen(s);
    if (len > m->n - m->pos) { m->ok = 0; return; }
    for (size_t i = 0; i < len; i++) {
        if (m->data[m->pos + i] != refleja((uint8_t)s[i], m->mirror)) {
            m->ok = 0;
            return;
        }
    }
    m->pos += len;
}

static void mc_jump(MC *m, int64_t cnt) {
    if (!m->ok || cnt == 0) return;
    uint8_t ch = (cnt > 0) ? '>' : '<';
    uint64_t num;
    if (cnt > 0) num = (uint64_t)cnt;
    else num = (uint64_t)(-(cnt + 1)) + 1u;
    ch = refleja(ch, m->mirror);
    if (num > (uint64_t)(m->n - m->pos)) { m->ok = 0; return; }
    const uint8_t *p = m->data + m->pos;
    for (uint64_t i = 0; i < num; i++) {
        if (p[i] != ch) { m->ok = 0; return; }
    }
    m->pos += (size_t)num;
}

static void match_lectura_der(MC *m, int64_t K) {
    mc_lit(m, WALKER_DER);
    mc_jump(m, K);
    mc_lit(m, "[");
    mc_lit(m, "-");
    mc_jump(m, -K);
    mc_lit(m, "+");
    mc_lit(m, ">");
    mc_lit(m, "+");
    mc_jump(m, K - 1);
    mc_lit(m, "]");
    mc_jump(m, -(K - 1));
    mc_lit(m, "[");
    mc_lit(m, "-");
    mc_jump(m, K - 1);
    mc_lit(m, "+");
    mc_jump(m, -(K - 1));
    mc_lit(m, "]");
    mc_lit(m, "<<");
    mc_lit(m, "[->[-<+>]<<]");
    mc_lit(m, ">");
}

static void match_escritura_der(MC *m, int64_t K) {
    mc_lit(m, WALKER_DER);
    mc_jump(m, K);
    mc_lit(m, "[-]");
    mc_jump(m, 2 - K);
    mc_lit(m, "[");
    mc_lit(m, "-");
    mc_jump(m, K - 2);
    mc_lit(m, "+");
    mc_jump(m, 2 - K);
    mc_lit(m, "]");
    mc_jump(m, -2);
    mc_lit(m, "<[-<]>");
}

typedef struct {
    int tipo;      /* 'L' o 'W' */
    int64_t K;
    int lado;      /* 'I' o 'D' */
    size_t largo;
} Corredor;

static int prefijo(const uint8_t *data, size_t n, size_t pos, const char *s) {
    size_t len = strlen(s);
    return pos + len <= n && memcmp(data + pos, s, len) == 0;
}

static int reconocer_corredor(const uint8_t *data, size_t n, size_t pos,
                              Corredor *res) {
    static const char WALKER_IZQ[] = "[-[-<+>]+<<[-<+>]>]";
    for (int pasada = 0; pasada < 2; pasada++) {
        const char *w = (pasada == 0) ? WALKER_IZQ : WALKER_DER;
        int lado = (pasada == 0) ? 'I' : 'D';
        if (!prefijo(data, n, pos, w)) continue;
        size_t p = pos + strlen(w);
        size_t q = p;
        while (q < n && (data[q] == '>' || data[q] == '<')) q++;
        int64_t K = 0;
        for (size_t r = p; r < q; r++) {
            if (data[r] == '>') K++;
            else K--;
        }
        for (int t = 0; t < 2; t++) {
            int tipo = (t == 0) ? 'L' : 'W';
            MC m = {data, n, pos, 1, (lado == 'I')};
            int64_t kk = (lado == 'I') ? -K : K;
            if (tipo == 'L') match_lectura_der(&m, kk);
            else match_escritura_der(&m, kk);
            if (m.ok) {
                res->tipo = tipo;
                res->K = K;
                res->lado = lado;
                res->largo = m.pos - pos;
                return 1;
            }
        }
    }
    return 0;
}

static PNodeVec *tokenizar_con_indice(const uint8_t *data, size_t n) {
    Parser ps;
    parser_init(&ps);
    const size_t ME = sizeof(PREF_MARCA) - 1;
    size_t i = 0;
    while (i < n) {
        uint8_t c = data[i];
        if (c == '+' || c == '-') {
            int64_t v = 0;
            while (i < n && (data[i] == '+' || data[i] == '-')) {
                v += (data[i] == '+') ? 1 : -1;
                i++;
            }
            if (v) parser_token(&ps, P_ADD, v);
        } else if (c == '>' || c == '<') {
            int64_t v = 0;
            int hecho = 0;
            while (i < n && (data[i] == '>' || data[i] == '<')) {
                if (data[i] == '<' && i + LARGO_MOV_ABRE <= n &&
                    data[i + 1] == '>' &&
                    memcmp(data + i, MARCA_MOV_ABRE, LARGO_MOV_ABRE) == 0) {
                    int64_t mv = 0;
                    size_t fin;
                    if (reconocer_mov(data, n, i, &mv, &fin)) {
                        if (v) parser_token(&ps, P_MOVE, v);
                        v = 0;
                        if (mv) parser_token(&ps, P_MOVE, mv);
                        i = fin;
                        hecho = 1;
                        continue;
                    }
                }
                if (data[i] == '>' && i + ME <= n && data[i + 1] == '<' &&
                    memcmp(data + i, PREF_MARCA, ME) == 0) {
                    int64_t vals[4];
                    size_t fin;
                    if (reconocer_arit(data, n, i, vals, &fin)) {
                        if (v) parser_token(&ps, P_MOVE, v);
                        v = 0;
                        parser_extra(&ps, P_ARIT, vals);
                        i = fin;
                        hecho = 1;
                        break;
                    }
                    if (reconocer_dyn(data, n, i, vals, &fin)) {
                        if (v) parser_token(&ps, P_MOVE, v);
                        v = 0;
                        parser_extra(&ps, P_DYN, vals);
                        i = fin;
                        hecho = 1;
                        break;
                    }
                }
                v += (data[i] == '>') ? 1 : -1;
                i++;
            }
            if (v) parser_token(&ps, P_MOVE, v);
            (void)hecho;
        } else if (c == '[') {
            Corredor r;
            if (i + 3 <= n && data[i + 1] == '-' && data[i + 2] == '[' &&
                reconocer_corredor(data, n, i, &r)) {
                parser_idx(&ps, r.tipo, r.K, r.lado);
                i += r.largo;
            } else {
                parser_abre(&ps);
                i++;
            }
        } else if (c == ']') {
            parser_cierra(&ps);
            i++;
        } else if (c == '.') {
            parser_token(&ps, P_OUT, 0);
            i++;
        } else if (c == ',') {
            parser_token(&ps, P_IN, 0);
            i++;
        } else {
            i++;
        }
    }
    if (ps.depth != 1) morir("corchete [ sin pareja");
    PNodeVec *raiz = ps.stack[0];
    free(ps.stack);
    return raiz;
}

/* --- nodos bajados -------------------------------------------------------- */

typedef struct NVec NVec;

typedef struct Efecto {
    int64_t dest;
    uint64_t coeff;
    uint8_t con_base;
    uint64_t base;
} Efecto;

enum {
    N_ADD, N_SET, N_OUT, N_IN, N_IDX, N_DYNOP, N_ARIT, N_LOOP, N_LIN, N_PTR, N_DYN
};

typedef struct Node {
    uint8_t type;
    union {
        struct { int64_t off; uint64_t n; } add;
        struct { int64_t off; uint64_t v; } set;
        struct { int64_t off; } outin;
        struct { int64_t off; int64_t k; uint8_t tipo, lado; } idx;
        struct { int64_t kind, io, oo, bo; } op;
        struct { int64_t off; NVec *body; } loop;
        struct { int64_t off; Efecto *ef; size_t nef; } lin;
        struct { int64_t d; } ptr;
        struct { NVec *body; int64_t fin; } dyn;
    } u;
} Node;

struct NVec {
    Node *nodes;
    size_t n, cap;
};

static NVec *nvec_nuevo(void) {
    NVec *v = xmalloc(sizeof *v);
    v->nodes = NULL;
    v->n = v->cap = 0;
    return v;
}

static void nvec_push(NVec *v, Node nd) {
    if (v->n == v->cap) {
        v->cap = v->cap ? v->cap * 2 : 8;
        v->nodes = xrealloc(v->nodes, v->cap * sizeof *v->nodes);
    }
    v->nodes[v->n++] = nd;
}

static void nvec_extiende(NVec *dst, const NVec *src) {
    if (!src->n) return;
    if (dst->n + src->n > dst->cap) {
        size_t cap = dst->cap ? dst->cap : 8;
        while (cap < dst->n + src->n) cap *= 2;
        dst->cap = cap;
        dst->nodes = xrealloc(dst->nodes, cap * sizeof *dst->nodes);
    }
    memcpy(dst->nodes + dst->n, src->nodes, src->n * sizeof *src->nodes);
    dst->n += src->n;
}

static void nvec_descartar(NVec *v) {
    if (!v) return;
    free(v->nodes);
    free(v);
}

/* --- mapa int64 -> int64 (para lineal_cuerpo) ----------------------------- */

typedef struct {
    int64_t *keys;
    int64_t *vals;
    uint8_t *used;
    size_t cap, count;
} MapaDelta;

static void mapa_init(MapaDelta *m) {
    m->cap = 16;
    m->count = 0;
    m->keys = xmalloc(m->cap * sizeof *m->keys);
    m->vals = xmalloc(m->cap * sizeof *m->vals);
    m->used = xcalloc(m->cap, 1);
}

static void mapa_free(MapaDelta *m) {
    free(m->keys); free(m->vals); free(m->used);
}

static void mapa_agranda(MapaDelta *m) {
    size_t vieja = m->cap;
    int64_t *ok = m->keys, *ov = m->vals;
    uint8_t *ou = m->used;
    m->cap *= 2;
    m->keys = xmalloc(m->cap * sizeof *m->keys);
    m->vals = xmalloc(m->cap * sizeof *m->vals);
    m->used = xcalloc(m->cap, 1);
    m->count = 0;
    for (size_t i = 0; i < vieja; i++) {
        if (!ou[i]) continue;
        size_t idx = (size_t)(mezcla((uint64_t)ok[i]) & (m->cap - 1));
        while (m->used[idx]) idx = (idx + 1) & (m->cap - 1);
        m->used[idx] = 1;
        m->keys[idx] = ok[i];
        m->vals[idx] = ov[i];
        m->count++;
    }
    free(ok); free(ov); free(ou);
}

static void mapa_suma(MapaDelta *m, int64_t k, int64_t v) {
    if ((m->count + 1) * 10 >= m->cap * 7) mapa_agranda(m);
    size_t idx = (size_t)(mezcla((uint64_t)k) & (m->cap - 1));
    while (m->used[idx] && m->keys[idx] != k) idx = (idx + 1) & (m->cap - 1);
    if (!m->used[idx]) {
        m->used[idx] = 1;
        m->keys[idx] = k;
        m->vals[idx] = 0;
        m->count++;
    }
    m->vals[idx] += v;
}

static int mapa_lee(MapaDelta *m, int64_t k, int64_t *out) {
    size_t idx = (size_t)(mezcla((uint64_t)k) & (m->cap - 1));
    while (m->used[idx]) {
        if (m->keys[idx] == k) { *out = m->vals[idx]; return 1; }
        idx = (idx + 1) & (m->cap - 1);
    }
    return 0;
}

typedef struct { int64_t off; uint64_t val; } ParDelta;

static int cmp_par_delta(const void *a, const void *b) {
    const ParDelta *x = a, *y = b;
    if (x->off < y->off) return -1;
    if (x->off > y->off) return 1;
    return 0;
}

/* Devuelve 1 si el cuerpo del bucle es lineal con d0 impar; rellena d0 y
 * efectos (array de pares (offset, delta) ya mascarados y ordenados). */
static int lineal_cuerpo(const PNodeVec *body, int64_t *d0_out,
                         ParDelta **ef_out, size_t *nef_out) {
    MapaDelta m;
    mapa_init(&m);
    int64_t off = 0;
    int es_lineal = 1;
    for (size_t i = 0; i < body->n; i++) {
        const PNode *nd = &body->nodes[i];
        if (nd->type == P_ADD) {
            mapa_suma(&m, off, nd->u.val);
        } else if (nd->type == P_MOVE) {
            off += nd->u.val;
        } else {
            es_lineal = 0;
            break;
        }
    }
    if (!es_lineal || off != 0) { mapa_free(&m); return 0; }
    int64_t d0 = 0;
    mapa_lee(&m, 0, &d0);
    if (d0 == 0 || d0 % 2 == 0) { mapa_free(&m); return 0; }
    size_t count = 0;
    for (size_t i = 0; i < m.cap; i++) {
        if (!m.used[i] || m.keys[i] == 0) continue;
        uint64_t dm = (uint64_t)m.vals[i] & MASK;
        if (dm) count++;
    }
    ParDelta *par = count ? xmalloc(count * sizeof *par) : NULL;
    size_t k = 0;
    for (size_t i = 0; i < m.cap; i++) {
        if (!m.used[i] || m.keys[i] == 0) continue;
        uint64_t dm = (uint64_t)m.vals[i] & MASK;
        if (!dm) continue;
        par[k].off = m.keys[i];
        par[k].val = dm;
        k++;
    }
    mapa_free(&m);
    if (count > 1) qsort(par, count, sizeof *par, cmp_par_delta);
    *d0_out = d0;
    *ef_out = par;
    *nef_out = count;
    return 1;
}

static uint64_t inverso_mod2_64(uint64_t a) {
    /* a impar: Newton da 1 bit -> 3 -> 6 -> 12 -> 24 -> 48 -> 96 */
    uint64_t x = a;
    for (int i = 0; i < 6; i++) x *= 2 - a * x;
    return x;
}

static void bajar(const PNodeVec *seq, int64_t off0, NVec **nodos_out,
                  int64_t *off_out) {
    NVec *nodos = nvec_nuevo();
    int64_t off = off0;
    for (size_t i = 0; i < seq->n; i++) {
        const PNode *nd = &seq->nodes[i];
        Node n;
        switch (nd->type) {
        case P_ADD: {
            uint64_t v = (uint64_t)nd->u.val & MASK;
            if (v) {
                memset(&n, 0, sizeof n);
                n.type = N_ADD;
                n.u.add.off = off;
                n.u.add.n = v;
                nvec_push(nodos, n);
            }
            break;
        }
        case P_MOVE:
            off += nd->u.val;
            break;
        case P_OUT:
            memset(&n, 0, sizeof n);
            n.type = N_OUT;
            n.u.outin.off = off;
            nvec_push(nodos, n);
            break;
        case P_IN:
            memset(&n, 0, sizeof n);
            n.type = N_IN;
            n.u.outin.off = off;
            nvec_push(nodos, n);
            break;
        case P_IDX:
            memset(&n, 0, sizeof n);
            n.type = N_IDX;
            n.u.idx.off = off;
            n.u.idx.tipo = nd->tipo;
            n.u.idx.k = nd->u.val;
            n.u.idx.lado = nd->lado;
            nvec_push(nodos, n);
            break;
        case P_DYN: {
            const int64_t *ex = g_extras[nd->extra];
            memset(&n, 0, sizeof n);
            n.type = N_DYNOP;
            n.u.op.kind = ex[0];
            n.u.op.io = off + ex[1];
            n.u.op.oo = off + ex[2];
            n.u.op.bo = off + ex[3];
            nvec_push(nodos, n);
            break;
        }
        case P_ARIT: {
            const int64_t *ex = g_extras[nd->extra];
            memset(&n, 0, sizeof n);
            n.type = N_ARIT;
            n.u.op.kind = ex[0];
            n.u.op.io = off + ex[1];
            n.u.op.oo = off + ex[2];
            n.u.op.bo = off + ex[3];
            nvec_push(nodos, n);
            break;
        }
        case P_LOOP: {
            PNodeVec *body = nd->u.body;
            if (nd->balanced) {
                int64_t d0;
                ParDelta *par = NULL;
                size_t npar = 0;
                if (lineal_cuerpo(body, &d0, &par, &npar)) {
                    if (npar == 0) {
                        memset(&n, 0, sizeof n);
                        n.type = N_SET;
                        n.u.set.off = off;
                        n.u.set.v = 0;
                        nvec_push(nodos, n);
                    } else {
                        uint64_t inv = inverso_mod2_64((uint64_t)d0 & MASK);
                        Efecto *ef = xmalloc(npar * sizeof *ef);
                        size_t k = 0;
                        for (size_t j = 0; j < npar; j++) {
                            uint64_t c = (uint64_t)(0ULL - par[j].val) * inv;
                            if (c) {
                                ef[k].dest = off + par[j].off;
                                ef[k].coeff = c;
                                ef[k].con_base = 0;
                                ef[k].base = 0;
                                k++;
                            }
                        }
                        if (k) {
                            memset(&n, 0, sizeof n);
                            n.type = N_LIN;
                            n.u.lin.off = off;
                            n.u.lin.ef = ef;
                            n.u.lin.nef = k;
                            nvec_push(nodos, n);
                        } else {
                            free(ef);
                            memset(&n, 0, sizeof n);
                            n.type = N_SET;
                            n.u.set.off = off;
                            n.u.set.v = 0;
                            nvec_push(nodos, n);
                        }
                    }
                    free(par);
                } else {
                    NVec *body_nodes;
                    int64_t fin;
                    bajar(body, off, &body_nodes, &fin);
                    memset(&n, 0, sizeof n);
                    n.type = N_LOOP;
                    n.u.loop.off = off;
                    n.u.loop.body = body_nodes;
                    nvec_push(nodos, n);
                }
            } else {
                if (off != 0) {
                    memset(&n, 0, sizeof n);
                    n.type = N_PTR;
                    n.u.ptr.d = off;
                    nvec_push(nodos, n);
                    off = 0;
                }
                NVec *body_nodes;
                int64_t fin;
                bajar(body, 0, &body_nodes, &fin);
                memset(&n, 0, sizeof n);
                n.type = N_DYN;
                n.u.dyn.body = body_nodes;
                n.u.dyn.fin = fin;
                nvec_push(nodos, n);
                off = 0;
            }
            pvec_liberar(body);
            break;
        }
        }
    }
    *nodos_out = nodos;
    *off_out = off;
}

/* --- conjunto de offsets -------------------------------------------------- */

typedef struct {
    int64_t *keys;
    uint8_t *used;
    size_t cap, count;
} IntSet;

static void iset_init(IntSet *s, size_t cap) {
    s->cap = cap < 16 ? 16 : cap;
    s->count = 0;
    s->keys = xmalloc(s->cap * sizeof *s->keys);
    s->used = xcalloc(s->cap, 1);
}

static void iset_free(IntSet *s) {
    free(s->keys); free(s->used);
}

static void iset_agranda(IntSet *s) {
    size_t vieja = s->cap;
    int64_t *ok = s->keys;
    uint8_t *ou = s->used;
    s->cap *= 2;
    s->keys = xmalloc(s->cap * sizeof *s->keys);
    s->used = xcalloc(s->cap, 1);
    s->count = 0;
    for (size_t i = 0; i < vieja; i++) {
        if (!ou[i]) continue;
        size_t idx = (size_t)(mezcla((uint64_t)ok[i]) & (s->cap - 1));
        while (s->used[idx]) idx = (idx + 1) & (s->cap - 1);
        s->used[idx] = 1;
        s->keys[idx] = ok[i];
        s->count++;
    }
    free(ok); free(ou);
}

static void iset_add(IntSet *s, int64_t k) {
    if ((s->count + 1) * 10 >= s->cap * 7) iset_agranda(s);
    size_t idx = (size_t)(mezcla((uint64_t)k) & (s->cap - 1));
    while (s->used[idx]) {
        if (s->keys[idx] == k) return;
        idx = (idx + 1) & (s->cap - 1);
    }
    s->used[idx] = 1;
    s->keys[idx] = k;
    s->count++;
}

static int iset_tiene(const IntSet *s, int64_t k) {
    size_t idx = (size_t)(mezcla((uint64_t)k) & (s->cap - 1));
    while (s->used[idx]) {
        if (s->keys[idx] == k) return 1;
        idx = (idx + 1) & (s->cap - 1);
    }
    return 0;
}

/* --- entorno de constantes ------------------------------------------------ */

typedef struct {
    int64_t key;
    uint64_t val;
    uint8_t used;
    uint8_t known;
} ESlot;

typedef struct {
    ESlot *slots;
    size_t cap, count;
    int cero;
} Entorno;

static void env_init(Entorno *e, int cero) {
    e->cap = 16;
    e->count = 0;
    e->cero = cero;
    e->slots = xcalloc(e->cap, sizeof *e->slots);
}

static void env_free(Entorno *e) {
    free(e->slots);
}

static void env_agranda(Entorno *e) {
    size_t vieja = e->cap;
    ESlot *old = e->slots;
    e->cap *= 2;
    e->slots = xcalloc(e->cap, sizeof *e->slots);
    e->count = 0;
    for (size_t i = 0; i < vieja; i++) {
        if (!old[i].used) continue;
        size_t idx = (size_t)(mezcla((uint64_t)old[i].key) & (e->cap - 1));
        while (e->slots[idx].used) idx = (idx + 1) & (e->cap - 1);
        e->slots[idx] = old[i];
        e->count++;
    }
    free(old);
}

static ESlot *env_busca(Entorno *e, int64_t k, int crear) {
    if (crear && (e->count + 1) * 10 >= e->cap * 7) env_agranda(e);
    size_t idx = (size_t)(mezcla((uint64_t)k) & (e->cap - 1));
    while (e->slots[idx].used) {
        if (e->slots[idx].key == k) return &e->slots[idx];
        idx = (idx + 1) & (e->cap - 1);
    }
    if (!crear) return NULL;
    e->slots[idx].used = 1;
    e->slots[idx].key = k;
    e->slots[idx].known = 0;
    e->slots[idx].val = 0;
    e->count++;
    return &e->slots[idx];
}

/* devuelve 1 si conoce el valor (lo deja en *val), 0 si es None */
static int env_leer(Entorno *e, int64_t o, uint64_t *val) {
    ESlot *s = env_busca(e, o, 0);
    if (s) {
        if (!s->known) return 0;
        *val = s->val;
        return 1;
    }
    if (e->cero) { *val = 0; return 1; }
    return 0;
}

static void env_fijar(Entorno *e, int64_t o, int conocido, uint64_t val) {
    ESlot *s = env_busca(e, o, 1);
    if (conocido) {
        s->known = 1;
        s->val = val & MASK;
    } else {
        s->known = 0;
        s->val = 0;
    }
}

static void env_invalidar_todo(Entorno *e) {
    if (e->count) memset(e->slots, 0, e->cap * sizeof *e->slots);
    e->count = 0;
    e->cero = 0;
}

/* --- memo de optimizar_ambito --------------------------------------------- */

typedef struct {
    uintptr_t vec;
    NVec *res;
    uint8_t cero;
    uint8_t used;
} MemoSlot;

typedef struct {
    MemoSlot *slots;
    size_t cap, count;
} Memo;

static void memo_init(Memo *m) {
    m->cap = 1024;
    m->count = 0;
    m->slots = xcalloc(m->cap, sizeof *m->slots);
}

static void memo_agranda(Memo *m) {
    size_t vieja = m->cap;
    MemoSlot *old = m->slots;
    m->cap *= 2;
    m->slots = xcalloc(m->cap, sizeof *m->slots);
    m->count = 0;
    for (size_t i = 0; i < vieja; i++) {
        if (!old[i].used) continue;
        uint64_t h = mezcla((uint64_t)old[i].vec ^ ((uint64_t)old[i].cero << 63));
        size_t idx = (size_t)(h & (m->cap - 1));
        while (m->slots[idx].used) idx = (idx + 1) & (m->cap - 1);
        m->slots[idx] = old[i];
        m->count++;
    }
    free(old);
}

static NVec *memo_get(Memo *m, const NVec *vec, int cero) {
    uintptr_t v = (uintptr_t)vec;
    uint64_t h = mezcla((uint64_t)v ^ ((uint64_t)(cero ? 1 : 0) << 63));
    size_t idx = (size_t)(h & (m->cap - 1));
    while (m->slots[idx].used) {
        if (m->slots[idx].vec == v && m->slots[idx].cero == (uint8_t)cero)
            return m->slots[idx].res;
        idx = (idx + 1) & (m->cap - 1);
    }
    return NULL;
}

static void memo_put(Memo *m, const NVec *vec, int cero, NVec *res) {
    if ((m->count + 1) * 10 >= m->cap * 7) memo_agranda(m);
    uintptr_t v = (uintptr_t)vec;
    uint64_t h = mezcla((uint64_t)v ^ ((uint64_t)(cero ? 1 : 0) << 63));
    size_t idx = (size_t)(h & (m->cap - 1));
    while (m->slots[idx].used) {
        if (m->slots[idx].vec == v && m->slots[idx].cero == (uint8_t)cero) {
            m->slots[idx].res = res;
            return;
        }
        idx = (idx + 1) & (m->cap - 1);
    }
    m->slots[idx].used = 1;
    m->slots[idx].vec = v;
    m->slots[idx].cero = (uint8_t)cero;
    m->slots[idx].res = res;
    m->count++;
}

/* --- optimizaciones ------------------------------------------------------- */

static void emitir_add(NVec *out, int64_t o, uint64_t n) {
    n &= MASK;
    if (!n) return;
    if (out->n) {
        Node *p = &out->nodes[out->n - 1];
        if (p->type == N_ADD && p->u.add.off == o) {
            uint64_t v = (p->u.add.n + n) & MASK;
            if (v) p->u.add.n = v;
            else out->n--;
            return;
        }
        if (p->type == N_SET && p->u.set.off == o) {
            p->u.set.v = (p->u.set.v + n) & MASK;
            return;
        }
    }
    Node nd;
    memset(&nd, 0, sizeof nd);
    nd.type = N_ADD;
    nd.u.add.off = o;
    nd.u.add.n = n;
    nvec_push(out, nd);
}

static void emitir_set(NVec *out, int64_t o, uint64_t v) {
    v &= MASK;
    if (out->n) {
        Node *p = &out->nodes[out->n - 1];
        if ((p->type == N_SET || p->type == N_ADD) && p->u.add.off == o) {
            int64_t off = o;
            memset(p, 0, sizeof *p);
            p->type = N_SET;
            p->u.set.off = off;
            p->u.set.v = v;
            return;
        }
    }
    Node nd;
    memset(&nd, 0, sizeof nd);
    nd.type = N_SET;
    nd.u.set.off = o;
    nd.u.set.v = v;
    nvec_push(out, nd);
}

static void emitir_in(NVec *out, int64_t o) {
    if (out->n) {
        Node *p = &out->nodes[out->n - 1];
        if ((p->type == N_SET || p->type == N_ADD) && p->u.add.off == o) {
            out->n--;
        }
    }
    Node nd;
    memset(&nd, 0, sizeof nd);
    nd.type = N_IN;
    nd.u.outin.off = o;
    nvec_push(out, nd);
}

static int efectos_iguales(const Efecto *a, size_t na, const Efecto *b, size_t nb) {
    if (na != nb) return 0;
    for (size_t i = 0; i < na; i++) {
        if (a[i].dest != b[i].dest || a[i].coeff != b[i].coeff ||
            a[i].con_base != b[i].con_base) return 0;
        if (a[i].con_base && a[i].base != b[i].base) return 0;
    }
    return 1;
}

static int igual_ambito(const NVec *a, const NVec *b) {
    if (a == b) return 1;
    if (a->n != b->n) return 0;
    for (size_t i = 0; i < a->n; i++) {
        const Node *x = &a->nodes[i];
        const Node *y = &b->nodes[i];
        if (x == y) continue;
        if (x->type != y->type) return 0;
        switch (x->type) {
        case N_ADD:
            if (x->u.add.off != y->u.add.off || x->u.add.n != y->u.add.n) return 0;
            break;
        case N_SET:
            if (x->u.set.off != y->u.set.off || x->u.set.v != y->u.set.v) return 0;
            break;
        case N_OUT:
        case N_IN:
            if (x->u.outin.off != y->u.outin.off) return 0;
            break;
        case N_IDX:
            if (x->u.idx.off != y->u.idx.off || x->u.idx.k != y->u.idx.k ||
                x->u.idx.tipo != y->u.idx.tipo || x->u.idx.lado != y->u.idx.lado)
                return 0;
            break;
        case N_DYNOP:
        case N_ARIT:
            if (x->u.op.kind != y->u.op.kind || x->u.op.io != y->u.op.io ||
                x->u.op.oo != y->u.op.oo || x->u.op.bo != y->u.op.bo) return 0;
            break;
        case N_LOOP:
            if (x->u.loop.off != y->u.loop.off ||
                x->u.loop.body != y->u.loop.body) return 0;
            break;
        case N_LIN:
            if (x->u.lin.off != y->u.lin.off ||
                !efectos_iguales(x->u.lin.ef, x->u.lin.nef,
                                 y->u.lin.ef, y->u.lin.nef)) return 0;
            break;
        case N_PTR:
            if (x->u.ptr.d != y->u.ptr.d) return 0;
            break;
        case N_DYN:
            if (x->u.dyn.body != y->u.dyn.body ||
                x->u.dyn.fin != y->u.dyn.fin) return 0;
            break;
        }
    }
    return 1;
}

static int escritura_dinamica(const NVec *nodos) {
    for (size_t i = 0; i < nodos->n; i++) {
        const Node *nd = &nodos->nodes[i];
        if (nd->type == N_IDX && nd->u.idx.tipo == 'W') return 1;
        if (nd->type == N_LOOP && escritura_dinamica(nd->u.loop.body)) return 1;
        if (nd->type == N_DYN && escritura_dinamica(nd->u.dyn.body)) return 1;
        if (nd->type == N_DYNOP || nd->type == N_ARIT) return 1;
    }
    return 0;
}

static void escrituras_rec(const NVec *nodos, IntSet *s) {
    for (size_t i = 0; i < nodos->n; i++) {
        const Node *nd = &nodos->nodes[i];
        switch (nd->type) {
        case N_ADD: case N_SET: case N_IN:
            iset_add(s, nd->u.outin.off);
            break;
        case N_IDX:
            iset_add(s, nd->u.idx.off);
            if (nd->u.idx.tipo == 'W') {
                int64_t off = nd->u.idx.off;
                iset_add(s, nd->u.idx.lado == 'I' ? off - 2 : off + 2);
            }
            break;
        case N_LIN: {
            iset_add(s, nd->u.lin.off);
            for (size_t k = 0; k < nd->u.lin.nef; k++)
                iset_add(s, nd->u.lin.ef[k].dest);
            break;
        }
        case N_LOOP:
            iset_add(s, nd->u.loop.off);
            escrituras_rec(nd->u.loop.body, s);
            break;
        case N_DYN:
            iset_add(s, 0);
            escrituras_rec(nd->u.dyn.body, s);
            break;
        case N_DYNOP:
            iset_add(s, nd->u.op.oo);
            break;
        case N_ARIT:
            iset_add(s, nd->u.op.io);
            iset_add(s, nd->u.op.oo);
            iset_add(s, nd->u.op.bo);
            break;
        default:
            break;
        }
    }
}

static void emitir_lin(NVec *out, int64_t off, const Efecto *efectos, size_t nef) {
    Efecto *ef = nef ? xmalloc(nef * sizeof *ef) : NULL;
    if (nef) memcpy(ef, efectos, nef * sizeof *ef);
    IntSet vistos;
    iset_init(&vistos, 16);
    /* quitar: indices de out (de arriba abajo) */
    size_t *quitar = NULL;
    size_t nquitar = 0, capq = 0;
    ssize_t i = (ssize_t)out->n - 1;
    while (i >= 0 && out->nodes[i].type == N_SET) {
        int64_t d = out->nodes[i].u.set.off;
        ssize_t idx = -1;
        for (size_t k = nef; k > 0; k--) {
            if (ef[k - 1].dest == d) { idx = (ssize_t)(k - 1); break; }
        }
        if (idx >= 0) {
            if (!iset_tiene(&vistos, d)) {
                if (!ef[idx].con_base) {
                    ef[idx].con_base = 1;
                    ef[idx].base = out->nodes[i].u.set.v & MASK;
                }
                iset_add(&vistos, d);
            }
            if (nquitar == capq) {
                capq = capq ? capq * 2 : 8;
                quitar = xrealloc(quitar, capq * sizeof *quitar);
            }
            quitar[nquitar++] = (size_t)i;
        }
        i--;
    }
    if (nquitar) {
        size_t start = (size_t)(i + 1);
        size_t fin = out->n;
        uint8_t *marca = xcalloc(fin - start, 1);
        for (size_t k = 0; k < nquitar; k++) marca[quitar[k] - start] = 1;
        size_t w = start;
        for (size_t j = start; j < fin; j++) {
            if (!marca[j - start]) out->nodes[w++] = out->nodes[j];
        }
        out->n = w;
        free(marca);
    }
    free(quitar);
    iset_free(&vistos);
    Node nd;
    memset(&nd, 0, sizeof nd);
    nd.type = N_LIN;
    nd.u.lin.off = off;
    nd.u.lin.ef = ef;
    nd.u.lin.nef = nef;
    nvec_push(out, nd);
}

static NVec *optimizar_ambito(NVec *nodos, int inicial_cero, Memo *memo);
static NVec *optimizar_segmento_fijo(NVec *seg, int cero_inicial, Memo *memo);

static NVec *pasada_segmento(const NVec *nodos, int cero_inicial, Memo *memo) {
    Entorno env;
    env_init(&env, cero_inicial);
    NVec *out = nvec_nuevo();
    for (size_t i = 0; i < nodos->n; i++) {
        const Node *nd = &nodos->nodes[i];
        switch (nd->type) {
        case N_ADD: {
            int64_t o = nd->u.add.off;
            uint64_t n = nd->u.add.n & MASK;
            if (!n) break;
            uint64_t v;
            if (!env_leer(&env, o, &v)) {
                emitir_add(out, o, n);
            } else {
                uint64_t nuevo = (v + n) & MASK;
                env_fijar(&env, o, 1, nuevo);
                emitir_set(out, o, nuevo);
            }
            break;
        }
        case N_SET: {
            int64_t o = nd->u.set.off;
            uint64_t val = nd->u.set.v & MASK;
            uint64_t v;
            if (env_leer(&env, o, &v) && v == val) break;
            emitir_set(out, o, val);
            env_fijar(&env, o, 1, val);
            break;
        }
        case N_OUT:
            nvec_push(out, *nd);
            break;
        case N_IN:
            emitir_in(out, nd->u.outin.off);
            env_fijar(&env, nd->u.outin.off, 0, 0);
            break;
        case N_LIN: {
            int64_t off = nd->u.lin.off;
            uint64_t v;
            int conocido = env_leer(&env, off, &v);
            if (conocido && v == 0) break;
            if (conocido) {
                env_fijar(&env, off, 1, 0);
                emitir_set(out, off, 0);
                for (size_t k = 0; k < nd->u.lin.nef; k++) {
                    const Efecto *ef = &nd->u.lin.ef[k];
                    int64_t dest = ef->dest;
                    uint64_t coeff = ef->coeff;
                    if (ef->con_base) {
                        uint64_t nuevo = (ef->base + coeff * v) & MASK;
                        env_fijar(&env, dest, 1, nuevo);
                        emitir_set(out, dest, nuevo);
                    } else {
                        uint64_t delta = (coeff * v) & MASK;
                        if (!delta) continue;
                        uint64_t viejo;
                        if (env_leer(&env, dest, &viejo)) {
                            uint64_t nuevo = (viejo + delta) & MASK;
                            env_fijar(&env, dest, 1, nuevo);
                            emitir_set(out, dest, nuevo);
                        } else {
                            emitir_add(out, dest, delta);
                        }
                    }
                }
            } else {
                emitir_lin(out, off, nd->u.lin.ef, nd->u.lin.nef);
                for (size_t k = 0; k < nd->u.lin.nef; k++)
                    env_fijar(&env, nd->u.lin.ef[k].dest, 0, 0);
                env_fijar(&env, off, 1, 0);
            }
            break;
        }
        case N_IDX: {
            nvec_push(out, *nd);
            int64_t off = nd->u.idx.off;
            if (nd->u.idx.tipo == 'L') {
                env_fijar(&env, off, 0, 0);
            } else {
                int64_t val_off = (nd->u.idx.lado == 'I') ? off - 2 : off + 2;
                env_invalidar_todo(&env);
                env_fijar(&env, off, 1, 0);
                env_fijar(&env, val_off, 1, 0);
            }
            break;
        }
        case N_DYNOP:
        case N_ARIT:
            nvec_push(out, *nd);
            env_invalidar_todo(&env);
            break;
        case N_LOOP: {
            int64_t off = nd->u.loop.off;
            uint64_t v;
            int conocido = env_leer(&env, off, &v);
            if (conocido && v == 0) break;
            NVec *body_opt = optimizar_ambito(nd->u.loop.body, 0, memo);
            Node nn;
            memset(&nn, 0, sizeof nn);
            nn.type = N_LOOP;
            nn.u.loop.off = off;
            nn.u.loop.body = body_opt;
            nvec_push(out, nn);
            if (escritura_dinamica(body_opt)) {
                env_invalidar_todo(&env);
            } else {
                IntSet wr;
                iset_init(&wr, 32);
                escrituras_rec(body_opt, &wr);
                for (size_t k = 0; k < wr.cap; k++) {
                    if (!wr.used[k]) continue;
                    int64_t o = wr.keys[k];
                    if (o != off) env_fijar(&env, o, 0, 0);
                }
                iset_free(&wr);
            }
            env_fijar(&env, off, 1, 0);
            break;
        }
        default:
            nvec_push(out, *nd);
            break;
        }
    }
    env_free(&env);
    return out;
}

static NVec *optimizar_segmento_fijo(NVec *seg, int cero_inicial, Memo *memo) {
    NVec *actual = seg;
    for (int it = 0; it < ITERACIONES_MAX; it++) {
        NVec *nuevo = pasada_segmento(actual, cero_inicial, memo);
        if (igual_ambito(nuevo, actual)) {
            nvec_descartar(actual);
            return nuevo;
        }
        nvec_descartar(actual);
        actual = nuevo;
    }
    return actual;
}

static NVec *optimizar_ambito(NVec *nodos, int inicial_cero, Memo *memo) {
    NVec *hit = memo_get(memo, nodos, inicial_cero);
    if (hit) return hit;
    NVec *res = nvec_nuevo();
    NVec *seg = nvec_nuevo();
    int primera = 1;
    for (size_t i = 0; i < nodos->n; i++) {
        const Node *nd = &nodos->nodes[i];
        if (nd->type == N_PTR || nd->type == N_DYN) {
            if (seg->n) {
                NVec *opt = optimizar_segmento_fijo(seg, primera && inicial_cero, memo);
                nvec_extiende(res, opt);
                nvec_descartar(opt);
            } else {
                nvec_descartar(seg);
            }
            seg = nvec_nuevo();
            primera = 0;
            if (nd->type == N_PTR) {
                if (nd->u.ptr.d != 0) nvec_push(res, *nd);
            } else {
                NVec *body_opt = optimizar_ambito(nd->u.dyn.body, 0, memo);
                Node nn;
                memset(&nn, 0, sizeof nn);
                nn.type = N_DYN;
                nn.u.dyn.body = body_opt;
                nn.u.dyn.fin = nd->u.dyn.fin;
                nvec_push(res, nn);
            }
        } else {
            nvec_push(seg, *nd);
        }
    }
    if (seg->n) {
        NVec *opt = optimizar_segmento_fijo(seg, primera && inicial_cero, memo);
        nvec_extiende(res, opt);
        nvec_descartar(opt);
    } else {
        nvec_descartar(seg);
    }
    memo_put(memo, nodos, inicial_cero, res);
    memo_put(memo, res, inicial_cero, res);
    return res;
}

/* --- emision de C --------------------------------------------------------- */

static void formato_literal(uint64_t v, char *buf) {
    v &= MASK;
    if (v <= (uint64_t)INT64_MAX) {
        sprintf(buf, "%llu", (unsigned long long)v);
    } else {
        uint64_t s = (uint64_t)(0ULL - v);
        if (s <= (uint64_t)INT64_MAX) {
            sprintf(buf, "(uint64_t)(-%llu)", (unsigned long long)s);
        } else {
            sprintf(buf, "%lluULL", (unsigned long long)v);
        }
    }
}

typedef struct {
    int absoluto;
    int mas_uno;
    FILE *f;
} Emisor;

static void acc(Emisor *e, int64_t o) {
    if (e->absoluto) fprintf(e->f, "tape[%lld]", (long long)o);
    else fprintf(e->f, "p[%lld]", (long long)o);
}

static void emitir_rec(Emisor *e, const NVec *nodos) {
    FILE *f = e->f;
    for (size_t i = 0; i < nodos->n; i++) {
        const Node *nd = &nodos->nodes[i];
        switch (nd->type) {
        case N_ADD: {
            int64_t o = nd->u.add.off;
            uint64_t n = nd->u.add.n & MASK;
            fputs("    ", f);
            acc(e, o);
            if (n <= (uint64_t)INT64_MAX) {
                fprintf(f, " += %llu;\n", (unsigned long long)n);
            } else if ((uint64_t)(0ULL - n) <= (uint64_t)INT64_MAX) {
                fprintf(f, " -= %llu;\n", (unsigned long long)(0ULL - n));
            } else {
                char lit[64];
                formato_literal(n, lit);
                fprintf(f, " += %s;\n", lit);
            }
            break;
        }
        case N_SET: {
            char lit[64];
            formato_literal(nd->u.set.v & MASK, lit);
            fputs("    ", f);
            acc(e, nd->u.set.off);
            fprintf(f, " = %s;\n", lit);
            break;
        }
        case N_OUT:
            fputs("    putchar((unsigned char)", f);
            acc(e, nd->u.outin.off);
            fputs(");\n", f);
            break;
        case N_IN:
            fputs("    { int c_ = in_byte(); ", f);
            acc(e, nd->u.outin.off);
            if (e->mas_uno) {
                fputs(" = (uint64_t)(c_ == EOF ? 0 : ((int)(unsigned char)c_ + 1)); }\n", f);
            } else {
                fputs(" = (uint64_t)(c_ == EOF ? 0 : (unsigned char)c_); }\n", f);
            }
            break;
        case N_IDX: {
            int64_t off = nd->u.idx.off;
            int tipo = nd->u.idx.tipo;
            int64_t K = nd->u.idx.k;
            int lado = nd->u.idx.lado;
            int64_t base;
            int64_t voff;
            if (lado == 'I') {
                base = off + K - 1;
                voff = off - 2;
            } else {
                base = off + 1 + K;
                voff = off + 2;
            }
            fputs("    { uint64_t i_ = ", f);
            acc(e, off);
            fputs(" - 1; ", f);
            if (e->absoluto) {
                fprintf(f, "int64_t b_ = (int64_t)(%lld); ", (long long)base);
            } else {
                fputs("uint64_t pb_ = ((uintptr_t)p >= (uintptr_t)tape && "
                      "(uintptr_t)p < (uintptr_t)(tape + TAPE)) ? "
                      "(uint64_t)(p - tape) : 0ULL; ", f);
                fprintf(f, "int64_t b_ = (int64_t)pb_ + (int64_t)(%lld); ",
                        (long long)base);
            }
            fputs("uint64_t base_ = (b_ < 0) ? 0ULL : "
                  "((uint64_t)b_ >= TAPE ? (uint64_t)(TAPE - 1) : (uint64_t)b_); ",
                  f);
            if (lado == 'I') {
                fputs("if (i_ > base_) i_ = base_; ", f);
            } else {
                fputs("uint64_t max_i_ = (uint64_t)(TAPE - 1) - base_; "
                      "if (i_ > max_i_) i_ = max_i_; ", f);
            }
            if (tipo == 'L') {
                acc(e, off);
                fputs(" = tape[", f);
                if (lado == 'I') fputs("base_ - i_", f);
                else fputs("base_ + i_", f);
                fputs("]; }\n", f);
            } else {
                fputs("tape[", f);
                if (lado == 'I') fputs("base_ - i_", f);
                else fputs("base_ + i_", f);
                fputs("] = ", f);
                acc(e, voff);
                fputs("; ", f);
                acc(e, off);
                fputs(" = 0; ", f);
                acc(e, voff);
                fputs(" = 0; }\n", f);
            }
            break;
        }
        case N_PTR: {
            int64_t d = nd->u.ptr.d;
            if (d > 0) fprintf(f, "    p += %lld;\n", (long long)d);
            else fprintf(f, "    p -= %lld;\n", (long long)(-d));
            fputs("    if (!BF_P_OK(p)) p = tape;\n", f);
            break;
        }
        case N_LIN: {
            int64_t off = nd->u.lin.off;
            const Efecto *ef = nd->u.lin.ef;
            size_t nef = nd->u.lin.nef;
            if (nef == 1) {
                int64_t dest = ef[0].dest;
                uint64_t coeff = ef[0].coeff & MASK;
                fputs("    ", f);
                acc(e, dest);
                if (!ef[0].con_base) {
                    if (coeff == 1) {
                        fputs(" += ", f); acc(e, off); fputs(";\n", f);
                    } else if (coeff == MASK) {
                        fputs(" -= ", f); acc(e, off); fputs(";\n", f);
                    } else if (coeff <= (uint64_t)INT64_MAX) {
                        fprintf(f, " += %llu * ", (unsigned long long)coeff);
                        acc(e, off); fputs(";\n", f);
                    } else if ((uint64_t)(0ULL - coeff) <= (uint64_t)INT64_MAX) {
                        fprintf(f, " -= %llu * ",
                                (unsigned long long)(0ULL - coeff));
                        acc(e, off); fputs(";\n", f);
                    } else {
                        char lit[64];
                        formato_literal(coeff, lit);
                        fprintf(f, " += %s * ", lit);
                        acc(e, off); fputs(";\n", f);
                    }
                } else {
                    uint64_t base = ef[0].base & MASK;
                    char lit[64];
                    char varb[128], mul[256];
                    if (e->absoluto)
                        snprintf(varb, sizeof varb, "tape[%lld]", (long long)off);
                    else
                        snprintf(varb, sizeof varb, "p[%lld]", (long long)off);
                    if (coeff == 1) {
                        snprintf(mul, sizeof mul, "%s", varb);
                    } else if (coeff == MASK) {
                        snprintf(mul, sizeof mul, "(0ULL - %s)", varb);
                    } else if (coeff <= (uint64_t)INT64_MAX) {
                        snprintf(mul, sizeof mul, "%llu * %s",
                                 (unsigned long long)coeff, varb);
                    } else if ((uint64_t)(0ULL - coeff) <= (uint64_t)INT64_MAX) {
                        snprintf(mul, sizeof mul, "(0ULL - %llu * %s)",
                                 (unsigned long long)(0ULL - coeff), varb);
                    } else {
                        char clit[64];
                        formato_literal(coeff, clit);
                        snprintf(mul, sizeof mul, "%s * %s", clit, varb);
                    }
                    if (base == 0) {
                        fprintf(f, " = %s;\n", mul);
                    } else {
                        formato_literal(base, lit);
                        fprintf(f, " = %s + %s;\n", lit, mul);
                    }
                }
                fputs("    ", f);
                acc(e, off);
                fputs(" = 0;\n", f);
            } else {
                fputs("    { uint64_t v_ = ", f);
                acc(e, off);
                fputs(";\n", f);
                fputs("      ", f);
                acc(e, off);
                fputs(" = 0;\n", f);
                for (size_t k = 0; k < nef; k++) {
                    int64_t dest = ef[k].dest;
                    uint64_t coeff = ef[k].coeff & MASK;
                    char lit[64];
                    char mul[256];
                    if (coeff == 1) snprintf(mul, sizeof mul, "v_");
                    else if (coeff == MASK) snprintf(mul, sizeof mul, "(0ULL - v_)");
                    else {
                        formato_literal(coeff, lit);
                        snprintf(mul, sizeof mul, "%s * v_", lit);
                    }
                    fputs("      ", f);
                    if (!ef[k].con_base) {
                        acc(e, dest);
                        if (coeff == 1) fputs(" += v_;\n", f);
                        else if (coeff == MASK) fputs(" -= v_;\n", f);
                        else if (coeff <= (uint64_t)INT64_MAX) {
                            fprintf(f, " += %llu * v_;\n", (unsigned long long)coeff);
                        } else if ((uint64_t)(0ULL - coeff) <= (uint64_t)INT64_MAX) {
                            fprintf(f, " -= %llu * v_;\n",
                                    (unsigned long long)(0ULL - coeff));
                        } else {
                            fprintf(f, " += %s * v_;\n", lit);
                        }
                    } else {
                        uint64_t base = ef[k].base & MASK;
                        if (base == 0) {
                            acc(e, dest);
                            fprintf(f, " = %s;\n", mul);
                        } else {
                            formato_literal(base, lit);
                            acc(e, dest);
                            fprintf(f, " = %s + %s;\n", lit, mul);
                        }
                    }
                }
                fputs("    }\n", f);
            }
            break;
        }
        case N_ARIT: {
            int64_t kind = nd->u.op.kind;
            int64_t o1 = nd->u.op.io, o2 = nd->u.op.oo, o3 = nd->u.op.bo;
            if (kind >= 10 && kind <= 26) {
                int sh = (int)(kind - 10);
                fputs("    { uint64_t v_ = ", f);
                acc(e, o1);
                fputs("; ", f);
                acc(e, o2);
                fprintf(f, " = v_ >> %d; ", sh);
                acc(e, o3);
                fprintf(f, " = v_ & %lluULL; }\n",
                        (unsigned long long)((1ULL << sh) - 1ULL));
            } else if (kind >= 40 && kind <= 56) {
                int sh = (int)(kind - 40);
                fputs("    ", f);
                acc(e, o2);
                fputs(" = ", f);
                acc(e, o1);
                fprintf(f, " << %d;\n", sh);
            } else if (kind == 1) {
                fputs("    ", f);
                acc(e, o3); fputs(" = ", f); acc(e, o1);
                fputs(" - ", f); acc(e, o2); fputs(";\n", f);
            } else if (kind == 2) {
                fputs("    ", f);
                acc(e, o3); fputs(" = (", f); acc(e, o1);
                fputs(" < ", f); acc(e, o2); fputs(") ? 1ULL : 0ULL;\n", f);
            } else if (kind == 3) {
                fputs("    ", f);
                acc(e, o3); fputs(" = (uint64_t)(((uint64_t)", f);
                acc(e, o1); fputs(" * (uint64_t)", f); acc(e, o2);
                fputs(") >> 16);\n", f);
            } else if (kind == 4) {
                fputs("    ", f);
                acc(e, o3); fputs(" = ", f); acc(e, o2);
                fputs(" ? (", f); acc(e, o1); fputs(" / ", f); acc(e, o2);
                fputs(") : 0ULL;\n", f);
            } else {
                fprintf(stderr, "bf2c: arit kind desconocido: %lld\n",
                        (long long)kind);
                exit(1);
            }
            break;
        }
        case N_DYNOP: {
            int64_t kind = nd->u.op.kind;
            int64_t io = nd->u.op.io, oo = nd->u.op.oo, bo = nd->u.op.bo;
            fputs("    { uint64_t i_ = ", f);
            acc(e, io);
            fputs("; int64_t b_ = ", f);
            if (e->absoluto) {
                fprintf(f, "(int64_t)(%lld)", (long long)bo);
            } else {
                fputs("(int64_t)(((uintptr_t)p >= (uintptr_t)tape && "
                      "(uintptr_t)p < (uintptr_t)(tape + TAPE)) ? "
                      "(uint64_t)(p - tape) : 0ULL) + (int64_t)(", f);
                fprintf(f, "%lld)", (long long)bo);
            }
            fputs("; uint64_t base_ = (b_ < 0) ? 0ULL : "
                  "((uint64_t)b_ >= TAPE ? (uint64_t)(TAPE - 1) : (uint64_t)b_); "
                  "uint64_t max_i_ = ((uint64_t)(TAPE - 1) - base_) / 2ULL; "
                  "if (i_ > max_i_) i_ = max_i_; "
                  "uint64_t pos_ = base_ + 2ULL * i_; ", f);
            if (kind == 0) {
                acc(e, oo);
                fputs(" = tape[pos_]; }\n", f);
            } else {
                fputs("tape[pos_] = ", f);
                acc(e, oo);
                fputs("; }\n", f);
            }
            break;
        }
        case N_LOOP: {
            fputs("    while (", f);
            acc(e, nd->u.loop.off);
            fputs(") {\n", f);
            emitir_rec(e, nd->u.loop.body);
            fputs("    }\n", f);
            break;
        }
        case N_DYN: {
            fputs("    if (!BF_P_OK(p)) p = tape;\n", f);
            fputs("    while (p[0]) {\n", f);
            emitir_rec(e, nd->u.dyn.body);
            int64_t fin = nd->u.dyn.fin;
            if (fin) {
                if (fin > 0) fprintf(f, "        p += %lld;\n", (long long)fin);
                else fprintf(f, "        p -= %lld;\n", (long long)(-fin));
                fputs("        if (!BF_P_OK(p)) { p = tape; break; }\n", f);
            }
            fputs("    }\n", f);
            break;
        }
        }
    }
}

/* --- lectura de entrada --------------------------------------------------- */

static uint8_t *leer_fichero(const char *ruta, size_t *n_out) {
    int fd = open(ruta, O_RDONLY);
    if (fd < 0) {
        fprintf(stderr, "bf2c: no se puede abrir %s: %s\n", ruta, strerror(errno));
        exit(1);
    }
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < 0) {
        fprintf(stderr, "bf2c: no se puede leer %s: %s\n", ruta, strerror(errno));
        close(fd);
        exit(1);
    }
    size_t n = (size_t)st.st_size;
    if (n == 0) {
        close(fd);
        *n_out = 0;
        return xmalloc(1);
    }
    void *p = mmap(NULL, n, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (p == MAP_FAILED) {
        fprintf(stderr, "bf2c: mmap de %s fallo: %s\n", ruta, strerror(errno));
        exit(1);
    }
    *n_out = n;
    return (uint8_t *)p;
}

static int sera_absoluto(const PNodeVec *seq) {
    for (size_t i = 0; i < seq->n; i++) {
        const PNode *nd = &seq->nodes[i];
        if (nd->type == P_LOOP) {
            if (!nd->balanced || !sera_absoluto(nd->u.body)) return 0;
        }
    }
    return 1;
}

int main(int argc, char **argv) {
    int mas_uno = 0;
    int solo8_forzado = 0;
    const char *ruta = NULL;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--mas-uno") == 0) {
            mas_uno = 1;
        } else if (strcmp(argv[i], "--solo8") == 0) {
            solo8_forzado = 1;
        } else if (argv[i][0] != '-' && !ruta) {
            ruta = argv[i];
        } else {
            ruta = NULL;
            break;
        }
    }
    if (!ruta) {
        fprintf(stderr, "uso: bf2c [--mas-uno] [--solo8] lector.bf > lector.c\n");
        return 2;
    }

    int tiempos = getenv("BF2C_TIEMPOS") != NULL;
    double t0 = ahora_t();
    size_t n;
    uint8_t *buf = leer_fichero(ruta, &n);
    if (tiempos) fprintf(stderr, "bf2c: mmap %.2fs (%zu bytes)\n", ahora_t()-t0, n);
    size_t n_raw = n;
    /* Si ya son solo las 8 ordenes (el generador emite BF puro), no se
       compacta: asi el mmap sigue limpio y no ocupa RAM con el fichero.
       --solo8 evita el recorrido de verificacion cuando el llamante ya lo
       sabe (lector.bf generado por lector.py siempre es BF puro). */
    int solo8 = 1;
    if (!solo8_forzado) {
        for (size_t i = 0; i < n; i++) {
            uint8_t c = buf[i];
            if (!(c == '+' || c == '-' || c == '<' || c == '>' ||
                  c == '[' || c == ']' || c == '.' || c == ',')) {
                solo8 = 0;
                break;
            }
        }
    }
    if (!solo8) {
        mprotect(buf, n, PROT_READ | PROT_WRITE);
        size_t w = 0;
        for (size_t i = 0; i < n; i++) {
            uint8_t c = buf[i];
            if (c == '+' || c == '-' || c == '<' || c == '>' ||
                c == '[' || c == ']' || c == '.' || c == ',') {
                buf[w++] = c;
            }
        }
        n = w;
    }

    if (tiempos) fprintf(stderr, "bf2c: scan8 %.2fs\n", ahora_t()-t0);
    double t1 = ahora_t();
    PNodeVec *seq = tokenizar_con_indice(buf, n);
    if (tiempos) fprintf(stderr, "bf2c: tokenizar %.2fs\n", ahora_t()-t1);
    if (n_raw) munmap(buf, n_raw); else free(buf);
    t1 = ahora_t();
    int absoluto = sera_absoluto(seq);
    if (tiempos) fprintf(stderr, "bf2c: sera_absoluto %.2fs\n", ahora_t()-t1);
    NVec *nodos;
    int64_t fin_off;
    t1 = ahora_t();
    bajar(seq, 0, &nodos, &fin_off);
    pvec_liberar(seq);
    if (tiempos) fprintf(stderr, "bf2c: bajar %.2fs\n", ahora_t()-t1);
    Memo memo;
    memo_init(&memo);
    t1 = ahora_t();
    NVec *opt = optimizar_ambito(nodos, 1, &memo);
    if (tiempos) fprintf(stderr, "bf2c: optimizar %.2fs (nodos %zu)\n", ahora_t()-t1, opt->n);

    static char outbuf[1 << 20];
    setvbuf(stdout, outbuf, _IOFBF, sizeof outbuf);
    FILE *f = stdout;
    fputs("/* Generado por bf2c.py. No editar a mano. */\n", f);
    fputs("#include <stdint.h>\n", f);
    fputs("#include <stdio.h>\n", f);
    fputs("#include <stdlib.h>\n", f);
    fputs("#include <errno.h>\n", f);
    fputs("#include <unistd.h>\n", f);
    fprintf(f, "#define TAPE (%u)\n", (unsigned)TAPE);
    fputs("#define BF_P_OK(q) ((uintptr_t)(q) >= (uintptr_t)tape && "
          "(uintptr_t)(q) < (uintptr_t)(tape + TAPE))\n", f);
    fputs("static uint64_t tape[TAPE];\n", f);
    fputs("static unsigned char in_buf[1 << 16];\n", f);
    fputs("static size_t in_pos, in_len;\n", f);
    fputs("static int in_byte(void) {\n", f);
    fputs("    if (in_pos >= in_len) {\n", f);
    fputs("        ssize_t n;\n", f);
    fputs("        do { n = read(0, in_buf, sizeof in_buf); } "
          "while (n < 0 && errno == EINTR);\n", f);
    fputs("        if (n <= 0) return EOF;\n", f);
    fputs("        in_len = (size_t)n;\n", f);
    fputs("        in_pos = 0;\n", f);
    fputs("    }\n", f);
    fputs("    return in_buf[in_pos++];\n", f);
    fputs("}\n", f);
    fputs("int main(void) {\n", f);
    fputs("    setvbuf(stdout, NULL, _IOLBF, 1 << 20);\n", f);
    if (!absoluto) fputs("    uint64_t *p = tape;\n", f);
    Emisor e = {absoluto, mas_uno, f};
    t1 = ahora_t();
    emitir_rec(&e, opt);
    if (tiempos) fprintf(stderr, "bf2c: emitir %.2fs\n", ahora_t()-t1);
    if (!absoluto) fputs("    (void)p;\n", f);
    else fputs("    (void)tape;\n", f);
    fputs("    fflush(stdout);\n", f);
    fputs("    return 0;\n", f);
    fputs("}\n", f);
    if (tiempos) fprintf(stderr, "bf2c: total %.2fs\n", ahora_t()-t0);
    if (fflush(f) != 0) {
        fprintf(stderr, "bf2c: error escribiendo salida\n");
        return 1;
    }
    return 0;
}
