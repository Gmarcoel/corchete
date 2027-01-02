/* bf2c.c: transpilador de Brainfuck a C (portacion C de bf2c.py).
 *
 * Solo usa libc basica. Misma semantica que bf2c.py: tokenizador con
 * reconocimiento de los pasillos IDX de indice.py, de los saltos de salto.py
 * y de la aritmética y los accesos de arit_puro.py, optimizaciones a punto fijo
 * (fusiones, constantes, bucles lineales, asignaciones muertas) y emision
 * del mismo C (tape absoluto o puntero p, EOF=0; con --mas-uno cada byte
 * de entrada se guarda como byte+1 y EOF=0).
 *
 * Uso: bf2c [--mas-uno] [--solo8] lector.bf > lector.c
 *
 * --solo8 omite la verificacion de 8 bits de los datos de entrada.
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

#define TAPE (316000000u)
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
    P_ADD, P_MOVE, P_OUT, P_IN, P_IDX, P_DYN, P_ARIT, P_LOOP, P_CARGA, P_NUC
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
static uint32_t *g_exh; static size_t g_exh_cap;
static uint64_t hash_mem(const void *q, size_t n) {
    const uint8_t *p = q;
    uint64_t a = 0x9e3779b97f4a7c15ULL ^ n, x;
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        memcpy(&x, p + i, 8);
        a = (a ^ x) * 0xff51afd7ed558ccdULL; a ^= a >> 32;
    }
    return a;
}
static uint32_t guardar_extra(const int64_t vals[4]) {
    if (2 * (g_nextras + 1) > g_exh_cap) {
        g_exh_cap = g_exh_cap ? g_exh_cap * 2 : 1024;
        free(g_exh); g_exh = xcalloc(g_exh_cap, sizeof *g_exh);
        for (size_t i = 0; i < g_nextras; i++) {
            size_t k = hash_mem(g_extras[i], 32) & (g_exh_cap - 1);
            while (g_exh[k]) k = (k + 1) & (g_exh_cap - 1);
            g_exh[k] = (uint32_t)i + 1;
        }
    }
    size_t h = hash_mem(vals, 32) & (g_exh_cap - 1);
    for (; g_exh[h]; h = (h + 1) & (g_exh_cap - 1))
        if (memcmp(g_extras[g_exh[h] - 1], vals, 32) == 0) return g_exh[h] - 1;
    g_exh[h] = (uint32_t)g_nextras + 1;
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

/* Cuerpos ya vistos. Los PNode van a cero salvo sus campos y los hijos ya
 * estan unificados, asi que memcmp decide la igualdad de todo el subarbol. */
static PNodeVec **g_cu; static uint64_t *g_cuh; static size_t g_cu_cap, g_cu_n;
static PNodeVec *unifica(PNodeVec *b) {
    if (2 * (g_cu_n + 1) > g_cu_cap) {
        size_t vc = g_cu_cap; PNodeVec **v = g_cu; uint64_t *vh = g_cuh;
        g_cu_cap = vc ? vc * 2 : 1 << 16;
        g_cu = xcalloc(g_cu_cap, sizeof *g_cu); g_cuh = xcalloc(g_cu_cap, 8);
        for (size_t i = 0; i < vc; i++) if (v[i]) {
            size_t k = vh[i] & (g_cu_cap - 1);
            while (g_cu[k]) k = (k + 1) & (g_cu_cap - 1);
            g_cu[k] = v[i]; g_cuh[k] = vh[i];
        }
        free(v); free(vh);
    }
    size_t oct = b->n * sizeof *b->nodes;
    uint64_t h = hash_mem(b->nodes, oct);
    size_t k = h & (g_cu_cap - 1);
    for (; g_cu[k]; k = (k + 1) & (g_cu_cap - 1))
        if (g_cuh[k] == h && g_cu[k]->n == b->n &&
            (!b->n || memcmp(g_cu[k]->nodes, b->nodes, oct) == 0)) {
            pvec_liberar(b); return g_cu[k];
        }
    if (b->cap > b->n) { b->nodes = xrealloc(b->nodes, oct ? oct : 1); b->cap = b->n; }
    g_cu[k] = b; g_cuh[k] = h; g_cu_n++;
    return b;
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
    nd.u.body = unifica(body);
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

/* La misma lectura tal como la escribe cobertura.idx_get: los bucles de copia
 * llevan el '-' al final. */
static void match_lectura_der_fin(MC *m, int64_t K) {
    mc_lit(m, WALKER_DER);
    mc_jump(m, K);
    mc_lit(m, "[");
    mc_jump(m, -K);
    mc_lit(m, "+>+");
    mc_jump(m, K - 1);
    mc_lit(m, "-]");
    mc_jump(m, -(K - 1));
    mc_lit(m, "[");
    mc_jump(m, K - 1);
    mc_lit(m, "+");
    mc_jump(m, -(K - 1));
    mc_lit(m, "-]");
    mc_lit(m, "<<[->[-<+>]<<]>");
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
        for (int t = 0; t < 3; t++) {
            int tipo = (t == 2) ? 'W' : 'L';
            MC m = {data, n, pos, 1, (lado == 'I')};
            int64_t kk = (lado == 'I') ? -K : K;
            if (t == 0) match_lectura_der(&m, kk);
            else if (t == 1) match_lectura_der_fin(&m, kk);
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

/* Núcleos de generador/puro.py.  Son Brainfuck estándar: solo se bajan a una
 * instrucción si coincide la secuencia ENTERA, y lo que se emite deja todas las
 * celdas del marco igual que la ejecución literal. */
enum { NUC_MENOR, NUC_DIV, NUC_MUL, NUC_LEE, NUC_ESCRIBE, N_NUCLEOS };
static const struct { const char *s; int entra, sale; } NUCLEOS[N_NUCLEOS] = {
    /* entra: del puntero al principio del marco; sale: puntero final */
    {"[-]>[-]<<<[->>+<[->-]>[-<<[-]>>>]<<<]>[[-]<+>]<", -2, -2},
    {"[-]>[-]>[-]>[-]>[-]<<<<<"
     "<[->->+>>>+<<<<[>->]>[->>>[-<<<<+>>>>]>+<<]<<<<]", -2, -2},
    {"[-]>[-]<<<[->[->+>+<<]>>[-<<+>>]<<<]", -2, -2},
    {"[-[->>+<<]+>>]>[-<+>>+<]>[-<+>]<<<<[->>[-<<+>>]<<<<]>>", 0, 0},
    {"[->>[->>+<<]<<[->>+<<]+>>]>[-]>[-<+>]<<<<[-<<]>>", 0, 0},
};

/* Aritmética de generador/arit_puro.py: las mismas plantillas, con la misma
 * notación (dígitos: celdas del marco; A, B, C: operandos; `=n`: el puntero ya
 * está en la celda n).  Son Brainfuck estándar con los operandos en cualquier
 * sitio: se exige que coincida cada orden y cada movimiento, que los operandos
 * queden fuera del marco, y se deja el marco a cero como la ejecución literal. */
typedef struct { char *s; int tipo, celdas; } Plantilla;
static void anota_marco(int64_t off, int64_t tipo);
static Plantilla g_plant[40];
static int g_nplant;

static char *pl_pon(char *w, const char *s) {
    size_t n = strlen(s);
    memcpy(w, s, n + 1);
    return w + n;
}
static char *pl_limpia(char *w, int n) {
    for (int i = 0; i < n; i++) w += sprintf(w, "%d[-]", i);
    return w;
}
static char *pl_copia(char *w, char de, char a, char aux) {
    return w + sprintf(w, "%c[-%c+%c+%c]%c[-%c+%c]", de, a, aux, de, aux, de, aux);
}
static char *pl_saca(char *w, char de, char a) {
    return w + sprintf(w, "%c[-]%c[-%c+%c]", a, de, a, de);
}
static char *pl_pot2(char *w, int k) {
    w = pl_pon(w, "1+");
    while (k-- > 0) w = pl_pon(w, "1[-2++1]2[-1+2]");
    return w;
}
#define PL_DIVIDE "0[->->+>>>+<<<<[>->]>[->>>[-<<<<+>>>>]>+<<]<<<<]=0"

#define PL_MENOR "0[->>+<[->-]>[-<<[-]>>>]<<<]=0>[[-]<+>]<"

/* C = 1 si A es igual a lo que `b` deja en 1 y en 5; nada baja de cero */
static void pl_igual(char *w, const char *b) {
    w = pl_pon(pl_limpia(w, 7), "A[-0+6+2+A]2[-A+2]");
    w = pl_pon(pl_pon(w, b), PL_MENOR "0[-4+0]5[-0+5]6[-1+6]");
    pl_pon(w, PL_MENOR "0[-4+0]C[-]+4[-C-4]");
}

static void pl_nueva(const char *b, int tipo, int celdas) {
    g_plant[g_nplant].s = strdup(b);
    g_plant[g_nplant].tipo = tipo;
    g_plant[g_nplant++].celdas = celdas;
}

static void plantillas_prepara(void) {
    char b[2048], *w;
    w = pl_limpia(b, 4);
    w = pl_copia(w, 'A', '0', '2');
    w = pl_copia(w, 'B', '1', '2');
    w = pl_pon(w, PL_MENOR);
    pl_saca(w, '0', 'C');
    pl_nueva(b, 2, 4);
    pl_igual(b, "B[-1+5+2+B]2[-B+2]");
    pl_nueva(b, 5, 7);
    pl_igual(b, "K3[-1+5+3]");
    pl_nueva(b, 6, 7);
    w = pl_limpia(b, 2);
    w = pl_copia(w, 'B', '0', '1');
    pl_pon(w, "0[-C-0]");
    pl_nueva(b, 1, 2);
    w = pl_limpia(b, 3);
    w = pl_copia(w, 'A', '0', '2');
    w = pl_copia(w, 'B', '1', '2');
    pl_pon(w, "C[-]0[-C+0]1[-C-1]");
    pl_nueva(b, 1, 3);
    w = pl_limpia(b, 7);
    w = pl_copia(w, 'A', '0', '2');
    w = pl_copia(w, 'B', '1', '2');
    w = pl_pon(w, "2+1[>-]>[<<[-]>>->]=3" PL_DIVIDE "1[-]5[-]");
    pl_saca(w, '6', 'C');
    pl_nueva(b, 4, 7);
    w = pl_limpia(b, 7);
    w = pl_copia(w, 'A', '0', '2');
    w = pl_copia(w, 'B', '1', '2');
    w = pl_pon(w, "0[-1[-2+3+1]3[-1+3]0]1[-]2[-0+2]");
    w = pl_pot2(w, 16);
    w = pl_pon(w, PL_DIVIDE "1[-]5[-]");
    pl_saca(w, '6', 'C');
    pl_nueva(b, 3, 7);
    for (int k = 1; k <= 16; k++) {
        w = pl_limpia(b, 2);
        w = pl_copia(w, 'A', '0', '1');
        for (int j = 0; j < k; j++) w = pl_pon(w, "0[-1++0]1[-0+1]");
        pl_saca(w, '0', 'B');
        pl_nueva(b, 40 + k, 2);
        w = pl_limpia(b, 7);
        w = pl_copia(w, 'A', '0', '2');
        w = pl_pot2(w, k);
        w = pl_pon(w, PL_DIVIDE "1[-]");
        w = pl_saca(w, '6', 'B');
        pl_saca(w, '5', 'C');
        pl_nueva(b, 10 + k, 7);
    }
}

static size_t largo_racha(const uint8_t *d, size_t n, size_t i, uint8_t c) {
    size_t k = i;
    while (k < n && d[k] == c && k - i < 4096) k++;
    return k - i;
}

/* Salto largo de generador/salto.py, desde el primer `+`: deja un contador en el carril
 * (constante por factores, alternando dos celdas a distancia 2) y lo pasa de
 * tramo en tramo, `[-[->..+<..]>..]`.  Con el carril a cero solo mueve el
 * puntero. */
static int reconocer_salto(const uint8_t *d, size_t n, size_t i, int64_t *mv,
                           size_t *fin) {
    size_t p = i, k = largo_racha(d, n, p, '+');
    int64_t v = (int64_t)k, off = 0;
    p += k;
    while (p + 4 < n && d[p] == '[' && d[p + 1] == '-') {
        uint8_t va = d[p + 2], ve = va == '>' ? '<' : '>';
        if (va == '[') {
            if (d[p + 3] != '-') return 0;
            va = d[p + 4];
            if (va != '>' && va != '<') return 0;
            ve = va == '>' ? '<' : '>';
            size_t q = p + 4, s = largo_racha(d, n, q, va);
            q += s;
            if (q >= n || d[q++] != '+') return 0;
            if (largo_racha(d, n, q, ve) != s) return 0;
            q += s;
            if (q >= n || d[q++] != ']') return 0;
            if (largo_racha(d, n, q, va) != s) return 0;
            q += s;
            if (q >= n || d[q++] != ']') return 0;
            if (v <= 0) return 0;
            *mv = off + (va == '>' ? 1 : -1) * v * (int64_t)s;
            *fin = q;
            return 1;
        }
        if (va != '>' && va != '<') return 0;
        size_t q = p + 2;
        if (largo_racha(d, n, q, va) != 2) return 0;
        q += 2;
        size_t b = largo_racha(d, n, q, '+');
        q += b;
        if (!b || largo_racha(d, n, q, ve) != 2) return 0;
        q += 2;
        if (q >= n || d[q++] != ']' || largo_racha(d, n, q, va) != 2) return 0;
        q += 2;
        size_t mas = largo_racha(d, n, q, '+'), menos = largo_racha(d, n, q, '-');
        q += mas + menos;
        v = v * (int64_t)b + (int64_t)mas - (int64_t)menos;
        if (v <= 0 || v > INT32_MAX) return 0;
        off += va == '>' ? 2 : -2;
        p = q;
    }
    return 0;
}

/* Mueve *pos por la racha de > y < (y saltos largos) que empieza ahí. */
static int64_t racha(const uint8_t *data, size_t n, size_t *pos) {
    int64_t v = 0, mv;
    size_t i = *pos, fin;
    while (i < n && (data[i] == '>' || data[i] == '<' || data[i] == '+')) {
        if (data[i] == '+') {
            if (!reconocer_salto(data, n, i, &mv, &fin)) break;
            v += mv;
            i = fin;
        } else {
            v += data[i] == '>' ? 1 : -1;
            i++;
        }
    }
    *pos = i;
    return v;
}

/* Compara la plantilla `s` con el texto desde *pos, orden por orden, y anota
 * en `op` los operandos nuevos.  *cur es la celda del puntero, al entrar y al
 * salir; los operandos no pueden caer en las `celdas` primeras.  Con `sent` -1
 * la plantilla va en espejo. */
static int casa_texto(const uint8_t *data, size_t n, size_t *pos,
                      const char *s, int celdas, int sent, int64_t *donde,
                      int64_t op[3], int visto[3]) {
    size_t p = *pos;
    int64_t cur = *donde, pide = 0;   /* celda actual y movimiento pendiente */
    int libre = -1;                   /* operando todavía sin sitio */
    for (; *s; s++) {
        char c = *s;
        if (c >= '0' && c <= '9') {
            if (libre >= 0) return 0;
            pide += sent * (c - '0') - cur;
            cur = sent * (c - '0');
        } else if (c >= 'A' && c <= 'C') {
            int k = c - 'A';
            if (visto[k]) { pide += op[k] - cur; cur = op[k]; }
            else libre = k;
        } else if (c == '=') {
            cur = sent * (*++s - '0');
        } else if (c == 'K') {        /* constante en la celda 3: es el operando B */
            if (racha(data, n, &p) != pide + 3 - cur) return 0;
            pide = 0;
            cur = 3;
            size_t k = 0;
            while (p < n && data[p] == '+') p++, k++;
            op[1] = (int64_t)k;
            visto[1] = 1;
        } else if (c == '<' || c == '>') {
            pide += c == '>' ? sent : -sent;
            cur += c == '>' ? sent : -sent;
        } else {
            int64_t v = racha(data, n, &p);
            if (libre >= 0) {
                cur += v - pide;
                if (cur >= 0 && cur < celdas) return 0;
                op[libre] = cur;
                visto[libre] = 1;
                libre = -1;
            } else if (v != pide) return 0;
            pide = 0;
            if (p >= n || data[p] != (uint8_t)c) return 0;
            p++;
        }
    }
    *donde = cur - pide;
    *pos = p;
    return 1;
}

/* Todas empiezan en la celda 0 del marco con `[-]>[-]`. */
static int casa_plantilla(const uint8_t *data, size_t n, size_t i,
                          const Plantilla *pl, int64_t op[3], int64_t *sale,
                          size_t *largo) {
    size_t p = i;
    int visto[3] = {0, 0, 0};
    *sale = 0;
    if (!casa_texto(data, n, &p, pl->s, pl->celdas, 1, sale, op, visto)) return 0;
    /* un operando que coincide con otro que no debe: la plantilla corta */
    if (pl->tipo == 1 && !visto[0]) {
        if (op[1] == op[2]) return 0;
        op[0] = op[2];
        visto[0] = 1;
    }
    if (pl->tipo > 10 && pl->tipo <= 26 && op[1] == op[2]) return 0;
    for (int k = 0; k < 3; k++) if (!visto[k]) op[k] = 0;
    *largo = p - i;
    return 1;
}

static const Plantilla *reconocer_plantilla(const uint8_t *data, size_t n,
                                            size_t i, int64_t op[3],
                                            int64_t *sale, size_t *largo) {
    if (!prefijo(data, n, i, "[-]>[-]")) return NULL;
    if (!g_nplant) plantillas_prepara();
    for (int k = 0; k < g_nplant; k++)
        if (casa_plantilla(data, n, i, &g_plant[k], op, sale, largo))
            return &g_plant[k];
    return NULL;
}

/* Accesos indexados LEE y ESCRIBE de arit_puro.py, a partir de `A[-0`.  Las
 * cifras son celdas de la arena T0 D0 T1 D1 ...  Bajan a un acceso directo con
 * el carril T a cero, como los pasillos: si no lo está, la ejecución literal
 * daría otra cosa.  La tabla puede ir en espejo.  En vals: tipo, índice, el otro operando y la base,
 * relativos al puntero, que está en A. */
static const char ACC_LEE[] =
    "+2+A]2[-A+2]0[-[->>+<<]+>>]>[-<+>>+<]>[-<+>]<<<<[->>[-<<+>>]<<<<]>>=0"
    "B[-]0[-B+0]";
static const char ACC_ESCRIBE[] =
    "+2+A]2[-A+2]B[-2+4+B]4[-B+4]"
    "0[->>[->>+<<]<<[->>+<<]+>>]>[-]>[-<+>]<<<<[-<<]>>=0";
static int reconocer_acceso(const uint8_t *data, size_t n, size_t i,
                            int64_t vals[4], int64_t *sale, size_t *largo) {
    if (i + 2 >= n || data[i + 1] != '-') return 0;
    size_t p0 = i + 2;
    int64_t a = -racha(data, n, &p0);
    int sent = prefijo(data, n, p0, "+>>+") ? 1 : prefijo(data, n, p0, "+<<+") ? -1 : 0;
    if (!a || !sent) return 0;
    for (int k = 0; k < 2; k++) {
        size_t p = p0;
        int64_t op[3] = {a, 0, 0};
        int visto[3] = {1, 0, 0};
        *sale = 0;
        if (!casa_texto(data, n, &p, k ? ACC_ESCRIBE : ACC_LEE, 0, sent, sale,
                        op, visto)) continue;
        /* ningún operando en las celdas de trabajo, T-1 a T2 */
        int malo = 0;
        for (int j = 0; j < 2; j++)
            malo |= sent * op[j] >= -2 && sent * op[j] <= 4 && op[j] % 2 == 0;
        if (malo) return 0;
        vals[0] = sent > 0 ? k : k + 2;     /* +2: la tabla va hacia la izquierda */
        vals[1] = 0;
        vals[2] = op[1] - a;
        vals[3] = sent - a;
        *sale -= a;
        *largo = p - i;
        return 1;
    }
    return 0;
}

#define IDIOMA_CARGA ",[>>,]<<[<<]"

/* Ventana deslizante sobre stdin: solo se empieza un token si quedan
 * COLCHON octetos por delante (o ya es el final), que sobra para cualquier
 * patron. Asi no hace falta ni fichero intermedio ni tenerlo entero en RAM. */
#define VENTANA ((size_t)64 << 20)
#define COLCHON ((size_t)8 << 20)
static uint8_t *g_vent; static int g_vent_fin;
static size_t g_entrada;
static void ventana_llena(size_t *i, size_t *n) {
    memmove(g_vent, g_vent + *i, *n - *i);
    *n -= *i; *i = 0;
    while (*n < VENTANA && !g_vent_fin) {
        ssize_t r = read(0, g_vent + *n, VENTANA - *n);
        if (r < 0) { if (errno == EINTR) continue; morir("error leyendo stdin"); }
        if (r == 0) { g_vent_fin = 1; break; }
        size_t w = *n;                    /* fuera lo que no sea una orden */
        for (ssize_t k = 0; k < r; k++) {
            uint8_t c = g_vent[*n + (size_t)k];
            if (c == '+' || c == '-' || c == '<' || c == '>' ||
                c == '[' || c == ']' || c == '.' || c == ',') g_vent[w++] = c;
        }
        g_entrada += (size_t)r;
        *n = w;
    }
}

static PNodeVec *tokenizar_con_indice(const uint8_t *data, size_t n) {
    Parser ps;
    parser_init(&ps);
    size_t i = 0;
    for (;;) {
        if (g_vent && !g_vent_fin && i + COLCHON > n) ventana_llena(&i, &n);
        if (i >= n) break;
        uint8_t c = data[i];
        int64_t mv;
        size_t fin;
        if (c == '+' && reconocer_salto(data, n, i, &mv, &fin)) {
            parser_token(&ps, P_MOVE, mv);
            i = fin;
        } else if (c == '+' || c == '-') {
            int64_t v = 0;
            while (i < n && (data[i] == '+' || data[i] == '-')) {
                v += (data[i] == '+') ? 1 : -1;
                i++;
            }
            if (v) parser_token(&ps, P_ADD, v);
        } else if (c == '>' || c == '<') {
            int64_t v = 0;
            while (i < n && (data[i] == '>' || data[i] == '<')) {
                v += (data[i] == '>') ? 1 : -1;
                i++;
            }
            if (v) parser_token(&ps, P_MOVE, v);
        } else if (c == '[') {
            Corredor r;
            const Plantilla *pl;
            int64_t op[3], vac[4], sale;
            size_t largo;
            int nuc = 0;
            while (nuc < N_NUCLEOS && !prefijo(data, n, i, NUCLEOS[nuc].s)) nuc++;
            if (nuc < N_NUCLEOS) {
                int64_t vals[4] = {nuc, NUCLEOS[nuc].entra, 0, 0};
                parser_extra(&ps, P_NUC, vals);
                if (NUCLEOS[nuc].sale) parser_token(&ps, P_MOVE, NUCLEOS[nuc].sale);
                i += strlen(NUCLEOS[nuc].s);
            } else if ((pl = reconocer_plantilla(data, n, i, op, &sale, &largo))) {
                int64_t vals[4] = {pl->tipo, op[0], op[1], op[2]};
                if (pl->tipo == 6) {            /* A == constante: va en el tipo */
                    vals[0] = -1 - op[1];
                    vals[2] = op[0];
                }
                parser_extra(&ps, P_ARIT, vals);
                for (int k = 0; k < pl->celdas; k++) {
                    if (k) parser_token(&ps, P_MOVE, 1);
                    parser_abre(&ps);
                    parser_token(&ps, P_ADD, -1);
                    parser_cierra(&ps);
                }
                parser_token(&ps, P_MOVE, sale - (pl->celdas - 1));
                i += largo;
            } else if (reconocer_acceso(data, n, i, vac, &sale, &largo)) {
                parser_extra(&ps, P_DYN, vac);
                parser_token(&ps, P_MOVE, sale);
                i += largo;
            } else if (i + 3 <= n && data[i + 1] == '-' && data[i + 2] == '[' &&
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
            /* carga de la entrada en celdas alternas y vuelta al principio */
            if (prefijo(data, n, i, IDIOMA_CARGA)) {
                parser_token(&ps, P_CARGA, 0);
                parser_token(&ps, P_MOVE, -2);
                i += sizeof(IDIOMA_CARGA) - 1;
            } else {
                parser_token(&ps, P_IN, 0);
                i++;
            }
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
    uint8_t limpio;             /* dest valía 0: ver `junta_copia` */
    uint64_t base;
} Efecto;

enum {
    N_ADD, N_SET, N_OUT, N_IN, N_IDX, N_DYNOP, N_ARIT, N_LOOP, N_LIN, N_PTR, N_DYN, N_CARGA, N_NUC
};

typedef struct Node {
    uint8_t type;
    union {
        struct { int64_t off; uint64_t n; } add;
        struct { int64_t off; uint64_t v; } set;
        struct { int64_t off; } outin;
        struct { int64_t off; int64_t k; uint8_t tipo, lado; } idx;
        struct { int64_t kind, io, oo, bo; } op;
        /* casillas de h que harán falta después y al entrar; lo pone `vivas` */
        struct { int64_t off; NVec *body; struct Cuerpo *h; uint8_t *fuera; const uint8_t *entra; } loop;
        struct { int64_t off; Efecto *ef; size_t nef; int queda; } lin;   /* queda: off no se borra */
        struct { int64_t d; } ptr;
        struct { NVec *body; int64_t fin; } dyn;
    } u;
} Node;

/* Órdenes seguidas [a, b) con casillas que pueden vivir en variables */
typedef struct { size_t a, b, n; int64_t *c; uint8_t *como; } Trozo;
struct NVec {
    Node *nodes;
    size_t n, cap;
    Trozo *tz; size_t ntz;      /* los pone `vivas` */
};

static NVec *nvec_nuevo(void) {
    NVec *v = xmalloc(sizeof *v);
    v->nodes = NULL;
    v->n = v->cap = 0;
    v->tz = NULL; v->ntz = 0;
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
                  int64_t *off_out);
typedef struct { const PNodeVec *s; int64_t off, fin; NVec *res; } BSlot;
static BSlot *g_bs; static size_t g_bs_cap, g_bs_n;
static BSlot *bs_hueco(const PNodeVec *s, int64_t off) {
    if (2 * (g_bs_n + 1) > g_bs_cap) {
        size_t vc = g_bs_cap; BSlot *v = g_bs;
        g_bs_cap = vc ? vc * 2 : 1 << 16;
        g_bs = xcalloc(g_bs_cap, sizeof *g_bs);
        for (size_t i = 0; i < vc; i++) if (v[i].s) *bs_hueco(v[i].s, v[i].off) = v[i];
        free(v);
    }
    size_t k = mezcla((uint64_t)(uintptr_t)s ^ mezcla((uint64_t)off)) & (g_bs_cap - 1);
    while (g_bs[k].s && !(g_bs[k].s == s && g_bs[k].off == off)) k = (k + 1) & (g_bs_cap - 1);
    return &g_bs[k];
}
static void bajar_cuerpo(const PNodeVec *s, int64_t off, NVec **out, int64_t *fin) {
    BSlot *b = bs_hueco(s, off);
    if (!b->s) {
        bajar(s, off, out, fin);
        b = bs_hueco(s, off);
        b->s = s; b->off = off; b->fin = *fin; b->res = *out; g_bs_n++;
        return;
    }
    *out = b->res; *fin = b->fin;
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
        case P_CARGA:
            memset(&n, 0, sizeof n);
            n.type = N_CARGA;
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
        case P_NUC: {
            const int64_t *ex = g_extras[nd->extra];
            memset(&n, 0, sizeof n);
            n.type = N_NUC;
            n.u.op.kind = ex[0];
            n.u.op.io = off + ex[1];
            nvec_push(nodos, n);
            break;
        }
        case P_ARIT: {
            const int64_t *ex = g_extras[nd->extra];
            memset(&n, 0, sizeof n);
            n.type = N_ARIT;
            anota_marco(off, ex[0]);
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
                    bajar_cuerpo(body, off, &body_nodes, &fin);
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
                bajar_cuerpo(body, 0, &body_nodes, &fin);
                memset(&n, 0, sizeof n);
                n.type = N_DYN;
                n.u.dyn.body = body_nodes;
                n.u.dyn.fin = fin;
                nvec_push(nodos, n);
                off = 0;
            }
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
        case N_CARGA:
            if (x->u.outin.off != y->u.outin.off) return 0;
            break;
        case N_IDX:
            if (x->u.idx.off != y->u.idx.off || x->u.idx.k != y->u.idx.k ||
                x->u.idx.tipo != y->u.idx.tipo || x->u.idx.lado != y->u.idx.lado)
                return 0;
            break;
        case N_DYNOP:
        case N_ARIT:
        case N_NUC:
            if (x->u.op.kind != y->u.op.kind || x->u.op.io != y->u.op.io ||
                x->u.op.oo != y->u.op.oo || x->u.op.bo != y->u.op.bo) return 0;
            break;
        case N_LOOP:
            if (x->u.loop.off != y->u.loop.off ||
                x->u.loop.body != y->u.loop.body) return 0;
            break;
        case N_LIN:
            if (x->u.lin.off != y->u.lin.off || x->u.lin.queda != y->u.lin.queda ||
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
        if (nd->type == N_CARGA) return 1;
        if (nd->type == N_NUC && nd->u.op.kind == NUC_ESCRIBE) return 1;
        if (nd->type == N_DYNOP && (nd->u.op.kind & 1)) return 1;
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
            if (!nd->u.lin.queda) iset_add(s, nd->u.lin.off);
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
        case N_NUC: {
            static const int tocadas[N_NUCLEOS] = {4, 7, 4, 1, 3};
            for (int k = 0; k < tocadas[nd->u.op.kind]; k++)
                iset_add(s, nd->u.op.io + k);
            break;
        }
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
            ef[idx].limpio = 0;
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

typedef struct { const NVec *v; int dinamica; int64_t *k; size_t n; } WSlot;
static WSlot *g_ws; static size_t g_ws_cap, g_ws_n;
static const WSlot *escrituras_de(const NVec *v) {
    if (2 * (g_ws_n + 1) > g_ws_cap) {
        size_t vc = g_ws_cap; WSlot *w = g_ws;
        g_ws_cap = vc ? vc * 2 : 1 << 16;
        g_ws = xcalloc(g_ws_cap, sizeof *g_ws);
        for (size_t i = 0; i < vc; i++) if (w[i].v) {
            size_t k = mezcla((uint64_t)(uintptr_t)w[i].v) & (g_ws_cap - 1);
            while (g_ws[k].v) k = (k + 1) & (g_ws_cap - 1);
            g_ws[k] = w[i];
        }
        free(w);
    }
    size_t k = mezcla((uint64_t)(uintptr_t)v) & (g_ws_cap - 1);
    while (g_ws[k].v && g_ws[k].v != v) k = (k + 1) & (g_ws_cap - 1);
    WSlot *w = &g_ws[k];
    if (w->v) return w;
    w->v = v; g_ws_n++;
    w->dinamica = escritura_dinamica(v);
    if (!w->dinamica) {
        IntSet wr;
        iset_init(&wr, 32);
        escrituras_rec(v, &wr);
        w->k = xmalloc((wr.count + 1) * sizeof *w->k);
        for (size_t i = 0; i < wr.cap; i++) if (wr.used[i]) w->k[w->n++] = wr.keys[i];
        iset_free(&wr);
    }
    return w;
}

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
            if (conocido) {
                env_fijar(&env, off, 1, 0);
                if (v) emitir_set(out, off, 0);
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
        case N_CARGA:
            nvec_push(out, *nd);
            env_invalidar_todo(&env);
            break;
        case N_DYNOP:
            nvec_push(out, *nd);
            if (!(nd->u.op.kind & 1)) env_fijar(&env, nd->u.op.oo, 0, 0);
            else env_invalidar_todo(&env);
            break;
        case N_NUC: {
            int64_t m = nd->u.op.io;
            nvec_push(out, *nd);
            switch (nd->u.op.kind) {
            case NUC_MENOR:
                env_fijar(&env, m, 0, 0);
                for (int k = 1; k < 4; k++) env_fijar(&env, m + k, 1, 0);
                break;
            case NUC_DIV:
                for (int k = 0; k < 7; k++)
                    env_fijar(&env, m + k, k == 0 || (k > 1 && k < 5), 0);
                break;
            case NUC_MUL:
                env_fijar(&env, m, 1, 0);
                env_fijar(&env, m + 2, 0, 0);
                env_fijar(&env, m + 3, 1, 0);
                break;
            case NUC_LEE:
                env_fijar(&env, m, 0, 0);
                break;
            default:
                env_invalidar_todo(&env);
                env_fijar(&env, m, 1, 0);
                env_fijar(&env, m + 2, 1, 0);
                break;
            }
            break;
        }
        case N_ARIT: {
            /* solo cambian sus celdas de salida (véase la emisión) */
            int64_t kd = nd->u.op.kind;
            nvec_push(out, *nd);
            if (kd >= 10) env_fijar(&env, nd->u.op.oo, 0, 0);
            if (kd < 40) env_fijar(&env, nd->u.op.bo, 0, 0);
            break;
        }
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
            const WSlot *wr = escrituras_de(body_opt);
            if (wr->dinamica) env_invalidar_todo(&env);
            else for (size_t k = 0; k < wr->n; k++)
                if (wr->k[k] != off) env_fijar(&env, wr->k[k], 0, 0);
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

/* --- regiones: celdas fijas en variables locales ---------------------------
 * Una región es una racha de nodos de desplazamiento fijo.  Una celda va a una
 * local si ningún acceso indexado de la región puede alcanzarla; se carga al
 * entrar y se guarda al salir si alguien la escribe. */
static size_t g_lim_region = 12000;    /* nodos por región; 0 = sin regiones */
static size_t g_lim_trozo = 1500;      /* nodos por trozo; 0 = sin trozos */
static int g_en_region;
static int g_absoluto;                 /* el puntero no se mueve */
static const IntSet *g_prom;           /* celdas promovidas de la región abierta */

typedef struct { int64_t lo; int paso; } Alcance;   /* paso 0: todas hacia abajo; -2, una sí y otra no */
typedef struct {
    IntSet toca, escribe;
    Alcance *a; size_t na, ca;
} Region;

static size_t cuenta_nodos(const NVec *v, size_t tope) {
    /* tope+1 si no cabe o si hay algo que mueve el puntero */
    size_t t = 0;
    for (size_t i = 0; i < v->n && t <= tope; i++) {
        const Node *nd = &v->nodes[i];
        switch (nd->type) {
        case N_PTR: case N_DYN: case N_CARGA:
            return tope + 1;
        case N_DYNOP: case N_ARIT:
            /* sus tablas quedan por encima de casi todo y dejan pocas casillas
             * en variables: en una región entera sale más caro cargarlas */
            if (!g_absoluto || tope == g_lim_region) return tope + 1;
            t += 30; break;
        case N_LOOP: t += 1 + cuenta_nodos(nd->u.loop.body, tope); break;
        default: t++;
        }
    }
    return t > tope ? tope + 1 : t;
}

static void alcance(Region *r, int64_t lo, int paso) {
    for (size_t i = 0; i < r->na; i++)
        if (r->a[i].lo == lo && r->a[i].paso == paso) return;
    if (r->na == r->ca) {
        r->ca = r->ca ? 2 * r->ca : 8;
        r->a = xrealloc(r->a, r->ca * sizeof *r->a);
    }
    r->a[r->na].lo = lo; r->a[r->na++].paso = paso;
}

static int alcanzable(const Region *r, int64_t o) {
    for (size_t i = 0; i < r->na; i++) {
        const Alcance *a = &r->a[i];
        if (a->paso <= 0) { if (o <= a->lo && !(a->paso && (a->lo - o) & 1)) return 1; }
        else if (o >= a->lo && (o - a->lo) % a->paso == 0) return 1;
    }
    return 0;
}

/* --- lo que se sabe de cada casilla, a través de los bucles ----------------
 * `optimizar_ambito` empieza cada cuerpo sin saber nada.  Aquí se entra en él
 * con lo que valía cada casilla fuera, si sigue valiendo lo mismo al dar la
 * vuelta.  Un acceso por índice borra lo que se sabía de todas las casillas a
 * las que puede llegar, así que lo que queda está demostrado.  El mismo cuerpo
 * con lo mismo sabido se hace una vez. */
typedef struct { uint64_t v; uint8_t sabe; } Dato;
typedef struct Cuerpo Cuerpo;
typedef struct Version {
    Dato *entra, *sale;
    NVec *out;
    struct Version *sig;
} Version;
struct Cuerpo {
    const NVec *v;
    int64_t *c; size_t n;       /* casillas fijas que nombra, en orden */
    Alcance *a; size_t na;      /* hasta dónde escribe por índice */
    Alcance *l; size_t nl;      /* y desde dónde lee */
    Version *hechas; int cuantas;
    struct Vuelta *vueltas; int nvueltas;
};
static Cuerpo **g_cp; static size_t g_cp_cap, g_cp_n;
#define VERSIONES 24

static int cmp_i64(const void *a, const void *b) {
    int64_t x = *(const int64_t *)a, y = *(const int64_t *)b;
    return (x > y) - (x < y);
}

/* Lo que escribe un acceso por índice; 0 si no escribe así */
static int alcance_de(const Node *nd, Alcance *a) {
    if (nd->type == N_IDX && nd->u.idx.tipo == 'W') {
        int izq = nd->u.idx.lado == 'I';
        a->lo = izq ? nd->u.idx.off + nd->u.idx.k - 1 : nd->u.idx.off + 1 + nd->u.idx.k;
        a->paso = izq ? 0 : 1;
    } else if (nd->type == N_DYNOP && (nd->u.op.kind & 1)) {
        a->lo = nd->u.op.bo;
        a->paso = nd->u.op.kind & 2 ? -2 : 2;
    } else if (nd->type == N_NUC && nd->u.op.kind == NUC_ESCRIBE) {
        a->lo = nd->u.op.io + 1; a->paso = 2;
    } else if (nd->type == N_CARGA) {
        a->lo = nd->u.outin.off; a->paso = 2;
    } else return 0;
    /* fuera de la cinta se queda en el borde */
    if (a->lo < 0) { a->lo = 0; if (a->paso) a->paso = a->paso > 0; }
    if (a->lo >= (int64_t)TAPE) { a->lo = TAPE - 1; if (a->paso) a->paso = a->paso > 0; }
    return 1;
}

static int alcance_lee(const Node *nd, Alcance *a);
static Cuerpo *cuerpo_de(const NVec *v) {
    if (2 * (g_cp_n + 1) > g_cp_cap) {
        size_t vc = g_cp_cap; Cuerpo **w = g_cp;
        g_cp_cap = vc ? vc * 2 : 1 << 16;
        g_cp = xcalloc(g_cp_cap, sizeof *g_cp);
        for (size_t i = 0; i < vc; i++) if (w[i]) {
            size_t k = mezcla((uint64_t)(uintptr_t)w[i]->v) & (g_cp_cap - 1);
            while (g_cp[k]) k = (k + 1) & (g_cp_cap - 1);
            g_cp[k] = w[i];
        }
        free(w);
    }
    size_t h = mezcla((uint64_t)(uintptr_t)v) & (g_cp_cap - 1);
    while (g_cp[h] && g_cp[h]->v != v) h = (h + 1) & (g_cp_cap - 1);
    if (g_cp[h]) return g_cp[h];
    Cuerpo *q = xcalloc(1, sizeof *q);
    q->v = v; g_cp[h] = q; g_cp_n++;
    IntSet s; iset_init(&s, 32);
    Region r, l; memset(&r, 0, sizeof r); memset(&l, 0, sizeof l);
    for (size_t i = 0; i < v->n; i++) {
        const Node *nd = &v->nodes[i];
        Alcance a;
        if (alcance_de(nd, &a)) alcance(&r, a.lo, a.paso);
        if (alcance_lee(nd, &a)) alcance(&l, a.lo, a.paso);
        if (nd->type == N_CARGA) iset_add(&s, nd->u.outin.off - 2);
        switch (nd->type) {
        case N_ADD: case N_SET: case N_IN: case N_OUT: case N_CARGA:
            iset_add(&s, nd->u.outin.off); break;
        case N_IDX:
            iset_add(&s, nd->u.idx.off);
            if (nd->u.idx.tipo == 'W')
                iset_add(&s, nd->u.idx.off + (nd->u.idx.lado == 'I' ? -2 : 2));
            break;
        case N_DYNOP: iset_add(&s, nd->u.op.io); iset_add(&s, nd->u.op.oo); break;
        case N_ARIT:
            iset_add(&s, nd->u.op.io); iset_add(&s, nd->u.op.oo);
            iset_add(&s, nd->u.op.bo); break;
        case N_NUC: {
            static const int marco[N_NUCLEOS] = {4, 7, 4, 3, 3};
            for (int k = 0; k < marco[nd->u.op.kind]; k++) iset_add(&s, nd->u.op.io + k);
            break;
        }
        case N_LIN:
            iset_add(&s, nd->u.lin.off);
            for (size_t k = 0; k < nd->u.lin.nef; k++) iset_add(&s, nd->u.lin.ef[k].dest);
            break;
        case N_LOOP: {
            iset_add(&s, nd->u.loop.off);
            const Cuerpo *d = cuerpo_de(nd->u.loop.body);
            for (size_t k = 0; k < d->n; k++) iset_add(&s, d->c[k]);
            for (size_t k = 0; k < d->na; k++) alcance(&r, d->a[k].lo, d->a[k].paso);
            for (size_t k = 0; k < d->nl; k++) alcance(&l, d->l[k].lo, d->l[k].paso);
            break;
        }
        default: morir("puntero suelto");
        }
    }
    q->c = xmalloc((s.count + 1) * sizeof *q->c);
    for (size_t k = 0; k < s.cap; k++) if (s.used[k]) q->c[q->n++] = s.keys[k];
    qsort(q->c, q->n, sizeof *q->c, cmp_i64);
    iset_free(&s);
    q->a = r.a; q->na = r.na; q->l = l.a; q->nl = l.na;
    return q;
}

static size_t sitio(const Cuerpo *q, int64_t c) {
    size_t a = 0, b = q->n;
    while (a + 1 < b) { size_t m = (a + b) / 2; if (q->c[m] <= c) a = m; else b = m; }
    return a;
}
static void olvida(const Cuerpo *q, Dato *d, const Alcance *a, size_t na) {
    for (size_t j = 0; j < na; j++) {
        size_t i = 0, fin = q->n;
        if (a[j].paso > 0) { if (!q->n) return; i = sitio(q, a[j].lo); if (q->c[i] < a[j].lo) i++; }
        for (; i < fin; i++) {
            if (a[j].paso <= 0) { if (q->c[i] > a[j].lo) break;
                if (a[j].paso && (a[j].lo - q->c[i]) & 1) continue; }
            else if ((q->c[i] - a[j].lo) % a[j].paso) continue;
            d[i].sabe = 0; d[i].v = 0;
        }
    }
}

/* {v = a; a = 0; b += k*v; t = v}  a = t; t = 0   ->   b += k*a
 * Si no consta que t valiera 0 antes, hay que ponerlo. */
static int junta_copia(NVec *out, int64_t t, const Efecto *ef, size_t nef) {
    if (!out->n) return 0;
    Node *p = &out->nodes[out->n - 1];
    if (p->type != N_LIN || p->u.lin.queda || p->u.lin.off == t) return 0;
    int64_t a = p->u.lin.off;
    size_t it = p->u.lin.nef, ia = nef;
    for (size_t k = 0; k < p->u.lin.nef; k++) if (p->u.lin.ef[k].dest == t) it = k;
    for (size_t k = 0; k < nef; k++) if (ef[k].dest == a) ia = k;
    if (it == p->u.lin.nef || ia == nef) return 0;
    const Efecto *et = &p->u.lin.ef[it];
    if (!et->con_base || et->base || et->coeff != 1) return 0;
    if (!ef[ia].con_base || ef[ia].base || ef[ia].coeff != 1) return 0;
    for (size_t k = 0; k < nef; k++) {
        if (k != ia && ef[k].dest == t) return 0;
        for (size_t j = 0; j < p->u.lin.nef; j++)
            if (k != ia && p->u.lin.ef[j].dest == ef[k].dest) return 0;
    }
    int limpio = et->limpio;
    size_t n = 0;
    Efecto *e = xmalloc((p->u.lin.nef + nef) * sizeof *e);
    for (size_t k = 0; k < p->u.lin.nef; k++) if (k != it) e[n++] = p->u.lin.ef[k];
    for (size_t k = 0; k < nef; k++) if (k != ia) e[n++] = ef[k];
    if (!n) { free(e); out->n--; }
    else { p->u.lin.ef = e; p->u.lin.nef = n; p->u.lin.queda = 1; }
    if (!limpio) emitir_set(out, t, 0);
    return 1;
}

static const Version *conoce(Cuerpo *q, const Dato *entra);

static NVec *conoce_vec(const Cuerpo *q, const NVec *nodos, Dato *d) {
    NVec *out = nvec_nuevo();
#define D_(o) d[sitio(q, (o))]
#define PON_(o, s_, x) do { Dato *z_ = &D_(o); z_->sabe = (s_); z_->v = (s_) ? (x) : 0; } while (0)
    for (size_t i = 0; i < nodos->n; i++) {
        const Node *nd = &nodos->nodes[i];
        Alcance al;
        int dina = alcance_de(nd, &al);
        switch (nd->type) {
        case N_ADD: {
            Dato *x = &D_(nd->u.add.off);
            if (x->sabe) { x->v += nd->u.add.n; emitir_set(out, nd->u.add.off, x->v); }
            else emitir_add(out, nd->u.add.off, nd->u.add.n);
            break;
        }
        case N_SET: {
            Dato *x = &D_(nd->u.set.off);
            if (x->sabe && x->v == nd->u.set.v) break;
            emitir_set(out, nd->u.set.off, nd->u.set.v);
            x->sabe = 1; x->v = nd->u.set.v;
            break;
        }
        case N_IN:
            emitir_in(out, nd->u.outin.off); PON_(nd->u.outin.off, 0, 0); break;
        case N_LIN: {
            int64_t off = nd->u.lin.off;
            size_t nef = nd->u.lin.nef;
            Dato x = D_(off);
            Efecto *ef = xmalloc((nef + 1) * sizeof *ef);
            for (size_t k = 0; k < nef; k++) {
                ef[k] = nd->u.lin.ef[k];
                Dato *y = &D_(ef[k].dest);
                ef[k].limpio = y->sabe && !y->v;
                if (!ef[k].con_base && y->sabe) { ef[k].con_base = 1; ef[k].base = y->v; }
            }
            if (x.sabe) {
                if (x.v) emitir_set(out, off, 0);
                for (size_t k = 0; k < nef; k++) {
                    uint64_t m = ef[k].coeff * x.v;
                    if (!m && !nd->u.lin.ef[k].con_base) continue;
                    if (ef[k].con_base) {
                        emitir_set(out, ef[k].dest, ef[k].base + m);
                        PON_(ef[k].dest, 1, ef[k].base + m);
                    } else emitir_add(out, ef[k].dest, m);
                }
            } else {
                if (!junta_copia(out, off, ef, nef)) emitir_lin(out, off, ef, nef);
                for (size_t k = 0; k < nef; k++) PON_(ef[k].dest, 0, 0);
            }
            free(ef);
            PON_(off, 1, 0);
            break;
        }
        case N_IDX:
            nvec_push(out, *nd);
            if (dina) {
                olvida(q, d, &al, 1);
                PON_(nd->u.idx.off + (nd->u.idx.lado == 'I' ? -2 : 2), 1, 0);
                PON_(nd->u.idx.off, 1, 0);
            } else PON_(nd->u.idx.off, 0, 0);
            break;
        case N_OUT: nvec_push(out, *nd); break;
        case N_CARGA:
            nvec_push(out, *nd); olvida(q, d, &al, 1); break;
        case N_DYNOP:
            nvec_push(out, *nd);
            if (dina) olvida(q, d, &al, 1); else PON_(nd->u.op.oo, 0, 0);
            break;
        case N_ARIT:
            nvec_push(out, *nd);
            if (nd->u.op.kind >= 10) PON_(nd->u.op.oo, 0, 0);
            if (nd->u.op.kind < 40) PON_(nd->u.op.bo, 0, 0);
            break;
        case N_NUC: {
            int64_t m = nd->u.op.io;
            nvec_push(out, *nd);
            switch (nd->u.op.kind) {
            case NUC_MENOR:
                PON_(m, 0, 0); for (int k = 1; k < 4; k++) PON_(m + k, 1, 0); break;
            case NUC_DIV:
                for (int k = 0; k < 7; k++) PON_(m + k, k == 0 || (k > 1 && k < 5), 0);
                break;
            case NUC_MUL: PON_(m, 1, 0); PON_(m + 2, 0, 0); PON_(m + 3, 1, 0); break;
            case NUC_LEE: PON_(m, 0, 0); break;
            default: olvida(q, d, &al, 1); PON_(m, 1, 0); PON_(m + 2, 1, 0); break;
            }
            break;
        }
        case N_LOOP: {
            int64_t off = nd->u.loop.off;
            Dato c = D_(off);
            if (c.sabe && !c.v) break;
            Cuerpo *h = cuerpo_de(nd->u.loop.body);
            size_t ic = sitio(h, off);
            int esta = h->n && h->c[ic] == off;
            size_t *donde = xmalloc((h->n + 1) * sizeof *donde);
            Dato *e = xcalloc(h->n + 1, sizeof *e);
            for (size_t k = 0; k < h->n; k++) { donde[k] = sitio(q, h->c[k]); e[k] = d[donde[k]]; }
            const Version *v;
            int una = 0;
            for (;;) {
                v = conoce(h, e);
                if (esta && v->sale[ic].sabe && !v->sale[ic].v) { una = 1; break; }
                int cambia = 0;
                for (size_t k = 0; k < h->n; k++)
                    if (e[k].sabe && (!v->sale[k].sabe || v->sale[k].v != e[k].v)) {
                        e[k].sabe = 0; e[k].v = 0; cambia = 1;
                    }
                if (!cambia) break;
            }
            olvida(q, d, h->a, h->na);
            if (una && c.sabe) {
                /* entra siempre y una sola vez */
                nvec_extiende(out, v->out);
                for (size_t k = 0; k < h->n; k++) d[donde[k]] = v->sale[k];
            } else {
                Node nn; memset(&nn, 0, sizeof nn);
                nn.type = N_LOOP; nn.u.loop.off = off; nn.u.loop.body = v->out;
                nvec_push(out, nn);
                /* lo que se sabe entre o no entre */
                for (size_t k = 0; k < h->n; k++) {
                    Dato x = e[k];
                    if (h->c[k] == off) { x.sabe = 1; x.v = 0; }
                    if (x.sabe && !(v->sale[k].sabe && v->sale[k].v == x.v)) { x.sabe = 0; x.v = 0; }
                    d[donde[k]] = x;
                }
            }
            PON_(off, 1, 0);
            free(donde); free(e);
            break;
        }
        default: morir("puntero suelto");
        }
    }
    return out;
}

static const Version *conoce(Cuerpo *q, const Dato *entra) {
    size_t t = q->n * sizeof(Dato);
    Dato *nada = NULL;
    for (;;) {
        for (Version *v = q->hechas; v; v = v->sig) {
            size_t k = 0;
            while (k < q->n && v->entra[k].sabe == entra[k].sabe && v->entra[k].v == entra[k].v) k++;
            if (k == q->n) { free(nada); return v; }
        }
        /* demasiadas versiones: la que no supone nada */
        if (q->cuantas < VERSIONES || nada) break;
        entra = nada = xcalloc(q->n + 1, sizeof *nada);
    }
    Version *v = xcalloc(1, sizeof *v);
    v->entra = xmalloc(t + 1); memcpy(v->entra, entra, t);
    v->sale = xmalloc(t + 1); memcpy(v->sale, entra, t);
    v->out = conoce_vec(q, q->v, v->sale);
    v->sig = q->hechas; q->hechas = v; q->cuantas++;
    free(nada);
    return v;
}

static int sobra(const Node *nd);
static void mira_region(Region *r, const NVec *v) {
    static const int marco[N_NUCLEOS] = {4, 7, 4, 0, 0};
    for (size_t i = 0; i < v->n; i++) {
        const Node *nd = &v->nodes[i];
        if (sobra(nd)) continue;
        switch (nd->type) {
        case N_ADD: case N_SET: case N_IN: case N_OUT:
            iset_add(&r->toca, nd->u.outin.off); break;
        case N_LIN:
            iset_add(&r->toca, nd->u.lin.off);
            for (size_t k = 0; k < nd->u.lin.nef; k++)
                iset_add(&r->toca, nd->u.lin.ef[k].dest);
            break;
        case N_LOOP:
            iset_add(&r->toca, nd->u.loop.off);
            mira_region(r, nd->u.loop.body); break;
        case N_NUC: {
            int64_t m = nd->u.op.io;
            for (int k = 0; k < marco[nd->u.op.kind]; k++) iset_add(&r->toca, m + k);
            if (!marco[nd->u.op.kind]) {
                iset_add(&r->toca, m); iset_add(&r->toca, m + 2);
                alcance(r, m + 1, 2);
            }
            break;
        }
        case N_IDX: {
            int izq = nd->u.idx.lado == 'I';
            int64_t off = nd->u.idx.off, K = nd->u.idx.k;
            iset_add(&r->toca, off);
            if (nd->u.idx.tipo == 'W') iset_add(&r->toca, izq ? off - 2 : off + 2);
            alcance(r, izq ? off + K - 1 : off + 1 + K, izq ? 0 : 1);
            break;
        }
        case N_ARIT:
            iset_add(&r->toca, nd->u.op.bo);
            /* fallthrough */
        case N_DYNOP: {
            Alcance a;
            iset_add(&r->toca, nd->u.op.io); iset_add(&r->toca, nd->u.op.oo);
            if (nd->type == N_DYNOP && (alcance_de(nd, &a) || alcance_lee(nd, &a)))
                alcance(r, a.lo, a.paso);
            break;
        }
        default: break;
        }
    }
}

/* ¿vale 0 la celda c al acabar una vuelta del cuerpo, pase lo que pase? */
static int acaba_en_cero(const NVec *v, int64_t c) {
    for (size_t i = v->n; i-- > 0;) {
        const Node *nd = &v->nodes[i];
        NVec uno = {.nodes = (Node *)nd, .n = 1};
        switch (nd->type) {
        case N_OUT: continue;
        case N_SET: if (nd->u.set.off == c) return nd->u.set.v == 0; continue;
        case N_LIN: if (nd->u.lin.off == c && !nd->u.lin.queda) return 1; break;
        case N_LOOP: if (nd->u.loop.off == c) return 1; break;
        case N_ADD: case N_NUC: case N_IDX: case N_IN: case N_DYNOP: case N_ARIT: break;
        default: return 0;
        }
        if (cuenta_nodos(&uno, SIZE_MAX - 1) == SIZE_MAX) return 0;
        if (escritura_dinamica(&uno)) {
            Region r; memset(&r, 0, sizeof r);
            iset_init(&r.toca, 16); mira_region(&r, &uno);
            int a = alcanzable(&r, c);
            iset_free(&r.toca); free(r.a);
            if (a) return 0;
        }
        IntSet w; iset_init(&w, 16); escrituras_rec(&uno, &w);
        int esc = iset_tiene(&w, c);
        iset_free(&w);
        if (esc) return 0;
    }
    return 0;
}

/* --- lo que nadie va a leer -------------------------------------------------
 * Hacia atrás: con las casillas que harán falta después de cada orden, fuera
 * las escrituras de las demás.  Un acceso por índice hace falta que encuentre
 * todas las casillas a las que puede llegar. */
typedef struct Vuelta {
    uint8_t *sale, *entra;      /* casillas de su cuerpo que harán falta */
    NVec *out;
    struct Vuelta *sig;
} Vuelta;

/* Lo que lee un acceso por índice; 0 si no lee así */
static int alcance_lee(const Node *nd, Alcance *a) {
    if (nd->type == N_IDX && nd->u.idx.tipo == 'L') {
        int izq = nd->u.idx.lado == 'I';
        a->lo = izq ? nd->u.idx.off + nd->u.idx.k - 1 : nd->u.idx.off + 1 + nd->u.idx.k;
        a->paso = izq ? 0 : 1;
    } else if (nd->type == N_DYNOP && !(nd->u.op.kind & 1)) {
        a->lo = nd->u.op.bo;
        a->paso = nd->u.op.kind & 2 ? -2 : 2;
    } else if (nd->type == N_NUC && nd->u.op.kind == NUC_LEE) {
        a->lo = nd->u.op.io + 1; a->paso = 2;
    } else return 0;
    if (a->lo < 0) { a->lo = 0; if (a->paso) a->paso = a->paso > 0; }
    if (a->lo >= (int64_t)TAPE) { a->lo = TAPE - 1; if (a->paso) a->paso = a->paso > 0; }
    return 1;
}

static void despierta(const Cuerpo *q, uint8_t *d, const Alcance *a, size_t na) {
    for (size_t j = 0; j < na; j++) {
        size_t i = 0;
        if (!q->n) return;
        if (a[j].paso > 0) { i = sitio(q, a[j].lo); if (q->c[i] < a[j].lo) i++; }
        for (; i < q->n; i++) {
            if (a[j].paso <= 0) { if (q->c[i] > a[j].lo) break;
                if (a[j].paso && (a[j].lo - q->c[i]) & 1) continue; }
            else if ((q->c[i] - a[j].lo) % a[j].paso) continue;
            d[i] = 1;
        }
    }
}

static void pon_nodo(NVec *out, int type, int64_t off, uint64_t v) {
    Node n; memset(&n, 0, sizeof n);
    n.type = type; n.u.set.off = off; n.u.set.v = v;
    nvec_push(out, n);
}

static const Vuelta *vivas(Cuerpo *q, const uint8_t *sale);

/* Cierra el trozo abierto en out[a..]: `d` es lo que hace falta al entrar y
 * `fin` lo que hará falta al salir. */
enum { CARGA = 1, GUARDA = 2 };
static void cierra_trozo(const Cuerpo *q, NVec *out, size_t a, const uint8_t *d,
                         const uint8_t *fin) {
    if (out->n < a + 2) return;
    Region r, fijo; memset(&r, 0, sizeof r); memset(&fijo, 0, sizeof fijo);
    iset_init(&r.toca, 32); iset_init(&fijo.toca, 32);
    for (size_t i = a; i < out->n; i++) {
        NVec uno = {.nodes = &out->nodes[i], .n = 1};
        mira_region(&r, &uno);
        if (out->nodes[i].type != N_LOOP) mira_region(&fijo, &uno);
    }
    int64_t *c = xmalloc((r.toca.count + 1) * sizeof *c);
    size_t n = 0;
    for (size_t k = 0; k < r.toca.cap; k++) {
        if (!r.toca.used[k]) continue;
        int64_t o = r.toca.keys[k];
        size_t s = sitio(q, o);
        if (q->c[s] != o || alcanzable(&r, o)) continue;
        if (d[s] && (fin[s] || !iset_tiene(&fijo.toca, o))) continue;
        c[n++] = o;
    }
    qsort(c, n, sizeof *c, cmp_i64);
    if (n) {
        uint8_t *como = xmalloc(n);
        for (size_t k = 0; k < n; k++) {
            size_t s = sitio(q, c[k]);
            como[k] = (d[s] ? CARGA : 0) | (fin[s] ? GUARDA : 0);
        }
        if (!(out->ntz & (out->ntz - 1)))
            out->tz = xrealloc(out->tz, (out->ntz ? 2 * out->ntz : 1) * sizeof *out->tz);
        out->tz[out->ntz++] = (Trozo){a, out->n, n, c, como};
    } else free(c);
    iset_free(&r.toca); iset_free(&fijo.toca); free(r.a); free(fijo.a);
}

/* Las órdenes salen del revés; al final se les da la vuelta */
static NVec *vivas_vec(const Cuerpo *q, const NVec *nodos, uint8_t *d) {
    NVec *out = nvec_nuevo();
    uint8_t *fin = xmalloc(q->n + 1);
    size_t peso = 0, desde = 0;
#define V_(o) d[sitio(q, (o))]
    for (size_t i = nodos->n; i-- > 0;) {
        const Node *nd = &nodos->nodes[i];
        if (g_lim_trozo) {
            NVec uno = {.nodes = (Node *)nd, .n = 1};
            size_t w = cuenta_nodos(&uno, g_lim_trozo);
            if (peso && peso + w > g_lim_trozo) { cierra_trozo(q, out, desde, d, fin); peso = 0; }
            if (!peso && w <= g_lim_trozo) { memcpy(fin, d, q->n); desde = out->n; }
            if (w <= g_lim_trozo) peso += w;
        }
        Node nn = *nd;
        Alcance al;
        int lee = alcance_lee(nd, &al);
        switch (nd->type) {
        case N_SET:
            if (!V_(nd->u.set.off)) break;
            V_(nd->u.set.off) = 0;
            nvec_push(out, nn);
            break;
        case N_ADD:
            if (V_(nd->u.add.off)) nvec_push(out, nn);
            break;
        case N_OUT: V_(nd->u.outin.off) = 1; nvec_push(out, nn); break;
        case N_IN: V_(nd->u.outin.off) = 0; nvec_push(out, nn); break;
        case N_CARGA: V_(nd->u.outin.off - 2) = 1; nvec_push(out, nn); break;
        case N_LIN: {
            int64_t off = nd->u.lin.off;
            Efecto *ef = xmalloc((nd->u.lin.nef + 1) * sizeof *ef);
            size_t n = 0;
            for (size_t k = 0; k < nd->u.lin.nef; k++)
                if (V_(nd->u.lin.ef[k].dest)) ef[n++] = nd->u.lin.ef[k];
            int cero = !nd->u.lin.queda && V_(off);
            if (!n) {
                free(ef);
                if (cero) { pon_nodo(out, N_SET, off, 0); V_(off) = 0; }
                break;
            }
            for (size_t k = 0; k < n; k++) if (ef[k].con_base) V_(ef[k].dest) = 0;
            V_(off) = 1;
            nn.u.lin.ef = ef; nn.u.lin.nef = n; nn.u.lin.queda = !cero;
            nvec_push(out, nn);
            break;
        }
        case N_IDX: {
            int64_t off = nd->u.idx.off;
            if (lee) {
                if (!V_(off)) break;
                despierta(q, d, &al, 1);
            } else V_(off + (nd->u.idx.lado == 'I' ? -2 : 2)) = 1;
            V_(off) = 1;
            nvec_push(out, nn);
            break;
        }
        case N_DYNOP:
            if (lee) {
                if (!V_(nd->u.op.oo)) break;
                V_(nd->u.op.oo) = 0;
                despierta(q, d, &al, 1);
            } else V_(nd->u.op.oo) = 1;
            V_(nd->u.op.io) = 1;
            nvec_push(out, nn);
            break;
        case N_ARIT: {
            int64_t kd = nd->u.op.kind;
            int so = kd >= 10, sb = kd < 40;
            if (!(so && V_(nd->u.op.oo)) && !(sb && V_(nd->u.op.bo))) break;
            if (so) V_(nd->u.op.oo) = 0; 
            if (sb) V_(nd->u.op.bo) = 0;
            if (!so) V_(nd->u.op.oo) = 1;
            V_(nd->u.op.io) = 1;
            nvec_push(out, nn);
            break;
        }
        case N_NUC: {
            /* op.oo: casillas del marco que no hace falta poner a cero */
            static const uint8_t ceros[N_NUCLEOS] = {14, 29, 9, 0, 5};
            static const uint8_t datos[N_NUCLEOS] = {1, 98, 4, 1, 0};
            int64_t m = nd->u.op.io, kd = nd->u.op.kind;
            int c = ceros[kd], s = datos[kd], sirve = kd == NUC_LEE || kd == NUC_ESCRIBE;
            for (int k = 0; k < 7; k++) if (s >> k & 1 && V_(m + k)) sirve = 1;
            nn.u.op.oo = 0;
            for (int k = 6; k >= 0; k--) {
                if (!(c >> k & 1)) continue;
                if (!V_(m + k)) nn.u.op.oo |= 1 << k;
                else if (!sirve) { pon_nodo(out, N_SET, m + k, 0); V_(m + k) = 0; }
            }
            if (!sirve) break;
            for (int k = 0; k < 7; k++) if ((c | s) >> k & 1) V_(m + k) = 0;
            V_(m) = 1;
            V_(m + (kd == NUC_LEE || kd == NUC_ESCRIBE ? 2 : 1)) = 1;
            if (lee) despierta(q, d, &al, 1);
            nvec_push(out, nn);
            break;
        }
        case N_LOOP: {
            int64_t off = nd->u.loop.off;
            Cuerpo *h = cuerpo_de(nd->u.loop.body);
            size_t *donde = xmalloc((h->n + 1) * sizeof *donde);
            uint8_t *fuera = xmalloc(h->n + 1), *e = xmalloc(h->n + 1);
            for (size_t k = 0; k < h->n; k++) { donde[k] = sitio(q, h->c[k]); fuera[k] = d[donde[k]]; }
            memcpy(e, fuera, h->n);
            size_t ic = sitio(h, off);
            int esta = h->n && h->c[ic] == off;
            if (esta) e[ic] = 1;
            int una = acaba_en_cero(nd->u.loop.body, off);
            const Vuelta *v;
            for (;;) {
                v = vivas(h, e);
                if (una) break;
                int cambia = 0;
                for (size_t k = 0; k < h->n; k++)
                    if (v->entra[k] && !e[k]) { e[k] = 1; cambia = 1; }
                if (!cambia) break;
            }
            for (size_t k = 0; k < h->n; k++) d[donde[k]] = fuera[k] | v->entra[k];
            despierta(q, d, h->l, h->nl);
            V_(off) = 1;
            nn.u.loop.body = v->out; nn.u.loop.h = h; nn.u.loop.fuera = fuera;
            nn.u.loop.entra = v->entra;
            nvec_push(out, nn);
            free(donde); free(e);
            break;
        }
        default: morir("puntero suelto");
        }
    }
    if (peso) cierra_trozo(q, out, desde, d, fin);
    free(fin);
    for (size_t a = 0, b = out->ntz; a + 1 < b; a++) {
        Trozo x = out->tz[a]; out->tz[a] = out->tz[--b]; out->tz[b] = x;
    }
    for (size_t k = 0; k < out->ntz; k++) {
        size_t a = out->tz[k].a;
        out->tz[k].a = out->n - out->tz[k].b; out->tz[k].b = out->n - a;
    }
    for (size_t a = 0, b = out->n; a + 1 < b; a++) {
        Node x = out->nodes[a]; out->nodes[a] = out->nodes[--b]; out->nodes[b] = x;
    }
    return out;
}

static const Vuelta *vivas(Cuerpo *q, const uint8_t *sale) {
    uint8_t *todas = NULL;
    for (;;) {
        for (Vuelta *v = q->vueltas; v; v = v->sig)
            if (!memcmp(v->sale, sale, q->n)) { free(todas); return v; }
        if (q->nvueltas < VERSIONES || todas) break;
        sale = todas = xmalloc(q->n + 1);
        memset(todas, 1, q->n);
    }
    Vuelta *v = xcalloc(1, sizeof *v);
    v->sale = xmalloc(q->n + 1); memcpy(v->sale, sale, q->n);
    v->entra = xmalloc(q->n + 1); memcpy(v->entra, sale, q->n);
    v->out = vivas_vec(q, q->v, v->entra);
    v->sig = q->vueltas; q->vueltas = v; q->nvueltas++;
    free(todas);
    return v;
}

/* Los datos indexados van en una casilla sí y otra no.  Si el puntero no se mueve,
 * en C van juntos: la casilla x está en x/2, y las impares, en la segunda mitad. */
static int64_t sitio_c(int64_t x) {
    return x < 0 || x >= (int64_t)TAPE ? x : x / 2 + (x & 1) * (int64_t)(TAPE / 2);
}

static void acc(Emisor *e, int64_t o) {
    if (g_prom && iset_tiene(g_prom, o)) {
        fprintf(e->f, o < 0 ? "rn%lld" : "r%lld", (long long)(o < 0 ? -o : o));
        return;
    }
    if (e->absoluto) fprintf(e->f, "tape[%lld]", (long long)sitio_c(o));
    else fprintf(e->f, "p[%lld]", (long long)o);
}

typedef struct { const NVec *v; char *t; size_t n; uint64_t visto; uint32_t refs; int vueltas; } TSlot;
static TSlot *g_ts; static size_t g_ts_cap, g_ts_n;
static TSlot *ts_de(const NVec *v) {
    if (2 * (g_ts_n + 1) > g_ts_cap) {
        size_t vc = g_ts_cap; TSlot *w = g_ts;
        g_ts_cap = vc ? vc * 2 : 1 << 16;
        g_ts = xcalloc(g_ts_cap, sizeof *g_ts);
        for (size_t i = 0; i < vc; i++) if (w[i].v) {
            size_t k = mezcla((uint64_t)(uintptr_t)w[i].v) & (g_ts_cap - 1);
            while (g_ts[k].v) k = (k + 1) & (g_ts_cap - 1);
            g_ts[k] = w[i];
        }
        free(w);
    }
    size_t k = mezcla((uint64_t)(uintptr_t)v) & (g_ts_cap - 1);
    while (g_ts[k].v && g_ts[k].v != v) k = (k + 1) & (g_ts_cap - 1);
    if (!g_ts[k].v) { g_ts[k].v = v; g_ts_n++; }
    return &g_ts[k];
}
/* Las plantillas de aritmética dejan su marco a cero.  Si a esas celdas nadie
 * más las usa, ponerlas a cero no hace falta: siempre lo están.  Se cuenta con
 * que ningún acceso indexado se sale de su tabla hasta caer en el marco. */
static IntSet g_marcos, g_vivas;
static IntSet g_tes;            /* carriles T de los accesos por índice */
static int g_sin_marcos;
/* Celdas del marco de una plantilla, por su tipo. */
static int celdas_marco(int64_t tipo) {
    int n = 7;
    for (int k = 0; k < g_nplant; k++)
        if (g_plant[k].tipo == (tipo < 0 ? 6 : tipo) && g_plant[k].celdas < n)
            n = g_plant[k].celdas;
    return n;
}

static void anota_marco(int64_t off, int64_t tipo) {
    for (int k = celdas_marco(tipo); k--;) iset_add(&g_marcos, off + k);
}
static void mira_vivas(const Node *nd) {
    switch (nd->type) {
    case N_SET:
        if (nd->u.set.v) iset_add(&g_vivas, nd->u.set.off);
        break;
    case N_ADD: case N_IN: case N_OUT: case N_CARGA:
        iset_add(&g_vivas, nd->u.outin.off);
        break;
    case N_IDX:
        for (int k = -2; k <= 2; k++) iset_add(&g_vivas, nd->u.idx.off + k);
        break;
    case N_ARIT:
        iset_add(&g_vivas, nd->u.op.bo);
        /* fallthrough */
    case N_DYNOP:
        iset_add(&g_vivas, nd->u.op.io);
        iset_add(&g_vivas, nd->u.op.oo);
        break;
    case N_NUC:
        for (int k = 0; k < 7; k++) iset_add(&g_vivas, nd->u.op.io + k);
        if (nd->u.op.kind == NUC_LEE || nd->u.op.kind == NUC_ESCRIBE)
            iset_add(&g_tes, nd->u.op.io + 2);
        break;
    case N_LIN:
        iset_add(&g_vivas, nd->u.lin.off);
        for (size_t k = 0; k < nd->u.lin.nef; k++)
            iset_add(&g_vivas, nd->u.lin.ef[k].dest);
        break;
    case N_LOOP:
        iset_add(&g_vivas, nd->u.loop.off);
        break;
    default:
        g_sin_marcos = 0;       /* puntero suelto: las celdas no son fijas */
    }
}
static int sobra(const Node *nd) {
    return g_sin_marcos && nd->type == N_SET && !nd->u.set.v &&
           iset_tiene(&g_marcos, nd->u.set.off) &&
           !iset_tiene(&g_vivas, nd->u.set.off);
}
static void cuenta_refs(const NVec *v) {
    for (size_t i = 0; i < v->n; i++) {
        const Node *nd = &v->nodes[i];
        mira_vivas(nd);
        const NVec *b = nd->type == N_LOOP ? nd->u.loop.body : nd->type == N_DYN ? nd->u.dyn.body : NULL;
        if (b && ts_de(b)->refs++ == 0) cuenta_refs(b);
    }
}
static void emitir_rec(Emisor *e, const NVec *nodos);
static void emitir_cuerpo(Emisor *e, const NVec *v) {
    /* dentro de una región el texto depende de sus locales: no se comparte */
    if (g_prom || ts_de(v)->refs < 2) { emitir_rec(e, v); return; }
    if (!ts_de(v)->t) {
        char *t; size_t n;
        Emisor m = *e;
        m.f = open_memstream(&t, &n);
        if (!m.f) morir("open_memstream");
        emitir_rec(&m, v);
        if (fclose(m.f) != 0) morir("sin memoria");
        TSlot *s = ts_de(v);
        s->t = t; s->n = n;
    }
    TSlot *s = ts_de(v);
    fwrite(s->t, 1, s->n, e->f);
}

static void emitir_nodos(Emisor *e, const NVec *nodos);

/* Un bucle que solo guarda en fila los n octetos que vienen: se leen de una vez
 * todos menos el último, y del último, o del fin de la entrada, se encarga el
 * bucle, que va detrás tal cual. */
static void emitir_tira(Emisor *e, const Node *nd) {
    const NVec *b = nd->u.loop.body;
    if (b->n < 4 || b->n > 6 || b->nodes[0].type != N_IN) return;
    const Node *w = NULL;
    for (size_t k = 1; k < b->n && !w; k++) if (b->nodes[k].type == N_DYNOP) w = &b->nodes[k];
    if (!w) return;
    int64_t t = b->nodes[0].u.outin.off, n = nd->u.loop.off, i = w->u.op.io, bo = w->u.op.bo;
    if (w->u.op.kind != 1 || w->u.op.oo != t || i == n || i == t || n == t || bo < 0
        || bo >= (int64_t)TAPE) return;
    int64_t c[8] = {t, i, n};
    int ok = 0, nc = 3;
    for (size_t k = 1; k < b->n; k++) {
        const Node *a = &b->nodes[k];
        if (a == w) continue;
        if (a->type == N_SET) {         /* otra casilla, siempre a lo mismo */
            int64_t o = a->u.set.off;
            if (o == t || o == i || o == n) return;
            c[nc++] = o;
            continue;
        }
        if (a->type != N_ADD || ok == 3 || (ok && a < w)) return;
        if (a->u.add.off == i && a->u.add.n == 1 && a > w && !(ok & 1)) ok |= 1;
        else if (a->u.add.off == n && a->u.add.n == MASK && !(ok & 2)) ok |= 2;
        else return;
    }
    if (ok != 3) return;
    FILE *f = e->f;
    long long caben = (long long)(((int64_t)TAPE - 1 - bo) / 2), desde = (long long)sitio_c(bo);
    fputs("    { uint64_t bf_tira(uint64_t *, uint64_t); uint64_t i_ = ", f); acc(e, i);
    fputs(", n_ = ", f); acc(e, n);
    fprintf(f, "; if (n_ > 1 && i_ <= %lldU && n_ <= %lldU - i_", caben, caben);
    for (int k = 0; k < nc; k++)    /* que no se pise a sí mismo */
        if (!(g_prom && iset_tiene(g_prom, c[k])))
            fprintf(f, " && (uint64_t)%lldLL - i_ >= n_", (long long)sitio_c(c[k]) - desde);
    fprintf(f, ") { n_ = bf_tira(&tape[%lldU + i_], n_ - 1); ", desde);
    acc(e, i); fputs(" += n_; ", f); acc(e, n); fputs(" -= n_; } }\n", f);
}

typedef struct { int64_t c; uint64_t s; int64_t k; } Vale;      /* s = 0: es k */
typedef struct { uint64_t s; int64_t caben, lo, hi; size_t en; } Rango;
typedef struct { Vale *v; size_t n, cap; Rango *r; size_t nr, capr; } Estado;
static const Estado *g_estado;          /* lo que vale cada local: ver `est_de` */

static void emitir_region(Emisor *e, const NVec *v) {
    FILE *f = e->f;
    const Node *nl = &v->nodes[0];      /* el bucle */
    Region r; memset(&r, 0, sizeof r);
    iset_init(&r.toca, 64); iset_init(&r.escribe, 64);
    mira_region(&r, v);
    escrituras_rec(v, &r.escribe);
    int64_t *c = xmalloc(r.toca.count * sizeof *c);
    size_t n = 0;
    for (size_t k = 0; k < r.toca.cap; k++)
        if (r.toca.used[k] && !alcanzable(&r, r.toca.keys[k])) c[n++] = r.toca.keys[k];
    qsort(c, n, sizeof *c, cmp_i64);
    const IntSet *antes = g_prom;       /* las del trozo que la contiene */
    IntSet prom; iset_init(&prom, 64);
    if (antes) {
        size_t w = 0;
        for (size_t k = 0; k < n; k++) if (!iset_tiene(antes, c[k])) c[w++] = c[k];
        n = w;
        for (size_t k = 0; k < antes->cap; k++) if (antes->used[k]) iset_add(&prom, antes->keys[k]);
    }
    for (size_t k = 0; k < n; k++) iset_add(&prom, c[k]);
    const char *b = e->absoluto ? "tape" : "p";
    fputs("    {", f);
    for (size_t k = 0; k < n; k++) {
        fputs(" uint64_t ", f);
        g_prom = &prom; acc(e, c[k]); g_prom = NULL;
        const Cuerpo *h = nl->u.loop.h;
        size_t s = h && h->n ? sitio(h, c[k]) : 0;
        if (h && h->n && h->c[s] == c[k] && c[k] != nl->u.loop.off && !nl->u.loop.entra[s])
            fputs(" = 0;", f);          /* se escribe antes de leerse */
        else fprintf(f, " = %s[%lld];", b, (long long)(e->absoluto ? sitio_c(c[k]) : c[k]));
        if (k % 6 == 5) fputs("\n", f);
    }
    fputs("\n", f);
    g_prom = &prom; g_en_region = 1; g_estado = NULL;
    emitir_nodos(e, v);
    g_en_region = 0;
    for (size_t k = 0; k < n; k++) {
        if (!iset_tiene(&r.escribe, c[k])) continue;
        if (nl->u.loop.fuera && c[k] != nl->u.loop.off) {
            const Cuerpo *h = nl->u.loop.h;
            size_t s = h->n ? sitio(h, c[k]) : 0;
            if (h->n && h->c[s] == c[k] && !nl->u.loop.fuera[s]) continue;
        }
        fprintf(f, "    %s[%lld] = ", b, (long long)(e->absoluto ? sitio_c(c[k]) : c[k]));
        acc(e, c[k]);
        fputs(";\n", f);
    }
    g_prom = antes;
    fputs("    }\n", f);
    iset_free(&prom); iset_free(&r.toca); iset_free(&r.escribe);
    free(r.a); free(c);
}

/* ¿es un bucle de verdad, y no un «si» escrito como bucle? */
static int da_vueltas(const Node *nd) {
    TSlot *t = ts_de(nd->u.loop.body);
    if (t->visto == (uint64_t)nd->u.loop.off + 1) return t->vueltas;
    int r = !acaba_en_cero(nd->u.loop.body, nd->u.loop.off);
    t = ts_de(nd->u.loop.body);
    t->visto = (uint64_t)nd->u.loop.off + 1; t->vueltas = r;
    return r;
}

/* Una región es el bucle más de fuera que quepa entero: se carga y se guarda
 * una vez, no en cada vuelta.  Lo que se ejecuta una vez se queda en la cinta. */
static void emitir_rec(Emisor *e, const NVec *nodos) {
    if (g_en_region || !g_lim_region) { emitir_nodos(e, nodos); return; }
    const Trozo *t = nodos->tz, *tope = t + (g_prom ? 0 : nodos->ntz);
    IntSet prom;
    for (size_t i = 0; i < nodos->n; i++) {
        if (t < tope && t->a == i) {
            iset_init(&prom, 32);
            fputs("    {", e->f);
            for (size_t k = 0; k < t->n; k++) iset_add(&prom, t->c[k]);
            for (size_t k = 0; k < t->n; k++) {
                fputs(" uint64_t ", e->f);
                g_prom = &prom; acc(e, t->c[k]); g_prom = NULL;
                if (t->como[k] & CARGA) { fputs(" = ", e->f); acc(e, t->c[k]); }
                else fputs(" = 0", e->f);
                fputs(k % 6 == 5 ? ";\n" : ";", e->f);
            }
            fputs("\n", e->f);
            g_prom = &prom;
        }
        const Node *nd = &nodos->nodes[i];
        NVec uno = {.nodes = (Node *)nd, .n = 1};
        if (nd->type == N_LOOP && cuenta_nodos(&uno, g_lim_region) <= g_lim_region
            && da_vueltas(nd)) {
            /* no se carga nada si no va a entrar */
            fputs("    while (", e->f);
            acc(e, nd->u.loop.off);
            fputs(") {\n", e->f);
            emitir_region(e, &uno);
            fputs("    }\n", e->f);
        } else emitir_nodos(e, &uno);
        if (t < tope && t->b == i + 1) {
            g_prom = NULL;
            for (size_t k = 0; k < t->n; k++) {
                if (!(t->como[k] & GUARDA)) continue;
                fputs("    ", e->f); acc(e, t->c[k]); fputs(" = ", e->f);
                g_prom = &prom; acc(e, t->c[k]); g_prom = NULL;
                fputs(";\n", e->f);
            }
            fputs("    }\n", e->f);
            iset_free(&prom);
            t++;
        }
    }
}

/* --- comprobar una vez -----------------------------------------------------
 * Dentro de una región se sigue lo que vale cada local como «algo + k».  Los
 * accesos seguidos a algo+k1, algo+k2... se comprueban juntos en el primero: si
 * uno se fuera a salir se aborta igual, solo que antes, y entre medias no se lee
 * ni se escribe nada.  Lo ya comprobado no se vuelve a mirar. */
typedef struct { uint8_t nada, sin_t; int64_t baja, ancho; } Decide;
#define K_MAX ((int64_t)1 << 40)
static uint64_t g_simbolo;
static int g_sin_juntar;

static Vale *est_de(Estado *t, int64_t c) {
    static Vale suelta;         /* a lo que no es local le escriben por índice */
    if (!iset_tiene(g_prom, c)) { suelta = (Vale){c, ++g_simbolo, 0}; return &suelta; }
    for (size_t i = 0; i < t->n; i++) if (t->v[i].c == c) return &t->v[i];
    if (t->n == t->cap) {
        t->cap = t->cap ? 2 * t->cap : 32;
        t->v = xrealloc(t->v, t->cap * sizeof *t->v);
    }
    t->v[t->n] = (Vale){c, ++g_simbolo, 0};
    return &t->v[t->n++];
}

static void est_olvida(Estado *t, int64_t c) {
    for (size_t i = 0; i < t->n; i++)
        if (t->v[i].c == c) { t->v[i] = t->v[--t->n]; return; }
}

static void est_pon(Estado *t, int64_t c, uint64_t s, int64_t k) {
    if (k > K_MAX || k < -K_MAX) { est_olvida(t, c); return; }
    Vale *v = est_de(t, c);
    v->s = s; v->k = k;
}

static void est_rango(Estado *t, Rango r) {
    if (t->nr == t->capr) {
        t->capr = t->capr ? 2 * t->capr : 16;
        t->r = xrealloc(t->r, t->capr * sizeof *t->r);
    }
    t->r[t->nr++] = r;
}

static Estado est_copia(const Estado *t) {
    Estado n = {0};
    if (!t) return n;
    n = *t; n.cap = n.n + 8; n.capr = n.nr + 8;
    n.v = xmalloc(n.cap * sizeof *n.v); n.r = xmalloc(n.capr * sizeof *n.r);
    if (n.n) memcpy(n.v, t->v, n.n * sizeof *n.v);
    if (n.nr) memcpy(n.r, t->r, n.nr * sizeof *n.r);
    return n;
}

/* Una orden sin bucle, tal como la hace el C que se emite */
static void est_paso(Estado *t, const Node *nd) {
    switch (nd->type) {
    case N_ADD: {
        Vale v = *est_de(t, nd->u.add.off);
        int64_t n = (int64_t)nd->u.add.n;
        if (n > K_MAX || n < -K_MAX) est_olvida(t, v.c);
        else est_pon(t, v.c, v.s, v.k + n);
        break;
    }
    case N_SET:
        if ((nd->u.set.v & MASK) > (uint64_t)K_MAX) est_olvida(t, nd->u.set.off);
        else est_pon(t, nd->u.set.off, 0, (int64_t)nd->u.set.v);
        break;
    case N_LIN: {
        Vale o = *est_de(t, nd->u.lin.off);
        if (!nd->u.lin.queda && nd->u.lin.nef != 1) est_pon(t, o.c, 0, 0);
        for (size_t k = 0; k < nd->u.lin.nef; k++) {
            const Efecto *ef = &nd->u.lin.ef[k];
            int64_t b = (int64_t)ef->base;
            if (ef->con_base && ef->coeff == 1 && b <= K_MAX && b >= -K_MAX)
                est_pon(t, ef->dest, o.s, o.k + b);
            else est_olvida(t, ef->dest);
        }
        if (!nd->u.lin.queda && nd->u.lin.nef == 1) est_pon(t, o.c, 0, 0);
        break;
    }
    case N_NUC: {
        static const int pone[N_NUCLEOS][4] = {{0, -1}, {6, 5, 1, -1}, {2, -1}, {0, -1}, {-1}};
        static const int cero[N_NUCLEOS][5] = {{1, 2, 3, -1}, {0, 2, 3, 4, -1}, {0, 3, -1},
                                               {-1}, {0, 2, -1}};
        int64_t m = nd->u.op.io; int kd = (int)nd->u.op.kind;
        for (const int *p = pone[kd]; *p >= 0; p++) est_olvida(t, m + *p);
        for (const int *p = cero[kd]; *p >= 0; p++)
            if (!(nd->u.op.oo >> *p & 1)) est_pon(t, m + *p, 0, 0);
        if (kd == NUC_LEE) est_pon(t, m + 2, 0, 0);     /* si no, ha abortado */
        break;
    }
    case N_ARIT:
        if (nd->u.op.kind >= 10) est_olvida(t, nd->u.op.oo);
        if (nd->u.op.kind < 40) est_olvida(t, nd->u.op.bo);
        break;
    case N_DYNOP:
        if (!(nd->u.op.kind & 1)) est_olvida(t, nd->u.op.oo);
        break;
    default: break;
    }
}

/* Si c vale 0 al empezar una vuelta del cuerpo, ¿vale 0 al acabarla? */
static int deja_cero(const NVec *v, int64_t c) {
    int z = 1;
    for (size_t i = 0; i < v->n; i++) {
        const Node *nd = &v->nodes[i];
        switch (nd->type) {
        case N_ADD: case N_IN: if (nd->u.outin.off == c) z = 0; break;
        case N_SET: if (nd->u.set.off == c) z = !nd->u.set.v; break;
        case N_LIN:
            for (size_t k = 0; k < nd->u.lin.nef; k++) if (nd->u.lin.ef[k].dest == c) z = 0;
            if (nd->u.lin.off == c && !nd->u.lin.queda) z = 1;
            break;
        case N_NUC: {
            int64_t k = c - nd->u.op.io; int kd = (int)nd->u.op.kind;
            if (kd == NUC_LEE) { if (k == 0) z = 0; else if (k == 2) z = 1; break; }
            if (kd == NUC_ESCRIBE) {
                if ((k == 0 || k == 2) && !(nd->u.op.oo >> k & 1)) z = 1;
                break;
            }
            if (k >= 0 && k < 7) z = 0;
            break;
        }
        case N_OUT: break;
        case N_ARIT:
            if ((nd->u.op.kind >= 10 && nd->u.op.oo == c)
                || (nd->u.op.kind < 40 && nd->u.op.bo == c)) z = 0;
            break;
        case N_DYNOP: if (!(nd->u.op.kind & 1) && nd->u.op.oo == c) z = 0; break;
        case N_LOOP:
            if (nd->u.loop.off == c) { z = 1; break; }
            if (z) z = deja_cero(nd->u.loop.body, c);
            else {
                IntSet w; iset_init(&w, 16); escrituras_rec(nd->u.loop.body, &w);
                if (iset_tiene(&w, c)) z = 0;
                iset_free(&w);
            }
            break;
        default: return 0;
        }
    }
    return z;
}

/* Fuera lo que el cuerpo cambia */
static void est_tras(Estado *t, const NVec *cuerpo) {
    IntSet w; iset_init(&w, 32);
    escrituras_rec(cuerpo, &w);
    for (size_t i = t->n; i-- > 0;) {
        Vale v = t->v[i];
        if (!iset_tiene(&w, v.c)) continue;
        if (!v.s && !v.k && iset_tiene(&g_tes, v.c) && deja_cero(cuerpo, v.c)) continue;
        t->v[i] = t->v[--t->n];
    }
    iset_free(&w);
}

/* ¿se sabe seguir esta orden? */
static int est_llana(const Node *nd) {
    return nd->type == N_ADD || nd->type == N_SET || nd->type == N_LIN || nd->type == N_NUC
           || nd->type == N_ARIT || nd->type == N_DYNOP;
}

/* Decide las comprobaciones de las órdenes seguidas [a, b) */
static void est_decide(Estado *t, const NVec *v, size_t a, size_t b, Decide *d) {
    Rango *g = NULL; size_t ng = 0, cg = 0;
    for (size_t i = a; i < b; i++) {
        const Node *nd = &v->nodes[i];
        d[i] = (Decide){0};
        if (nd->type == N_NUC && (nd->u.op.kind == NUC_LEE || nd->u.op.kind == NUC_ESCRIBE)) {
            int64_t m = nd->u.op.io, caben = ((int64_t)TAPE - m - 1) / 2;
            Vale x = *est_de(t, m), te = *est_de(t, m + 2);
            d[i].sin_t = !te.s && !te.k;
            if (!x.s) d[i].nada = x.k >= 0 && x.k < caben;
            else {
                for (size_t k = 0; k < t->nr && !d[i].nada; k++)
                    d[i].nada = t->r[k].s == x.s && t->r[k].caben == caben
                                && t->r[k].lo <= x.k && x.k <= t->r[k].hi;
                size_t k = 0;
                while (k < ng && !(g[k].s == x.s && g[k].caben == caben)) k++;
                if (d[i].nada) k = ng;
                else if (k == ng) {
                    if (ng == cg) { cg = cg ? 2 * cg : 8; g = xrealloc(g, cg * sizeof *g); }
                    g[ng++] = (Rango){x.s, caben, x.k, x.k, i};
                    d[i].baja = x.k;            /* de momento, su k */
                } else {
                    int64_t lo = x.k < g[k].lo ? x.k : g[k].lo, hi = x.k > g[k].hi ? x.k : g[k].hi;
                    if (hi - lo < caben) { g[k].lo = lo; g[k].hi = hi; d[i].nada = 1; }
                }
            }
        }
        est_paso(t, nd);
    }
    for (size_t k = 0; k < ng; k++) {
        Decide *q = &d[g[k].en];
        q->baja = q->baja - g[k].lo; q->ancho = g[k].hi - g[k].lo;
        est_rango(t, g[k]);
    }
    free(g);
}

static void emitir_nodos(Emisor *e, const NVec *nodos) {
    FILE *f = e->f;
    int junta = g_en_region && e->absoluto && !g_sin_juntar;
    Estado est = {0}; Decide *dec = NULL; size_t hasta = 0;
    if (junta) { est = est_copia(g_estado); dec = xmalloc((nodos->n + 1) * sizeof *dec); }
    for (size_t i = 0; i < nodos->n; i++) {
        const Node *nd = &nodos->nodes[i];
        if (junta && i >= hasta && est_llana(nd)) {
            for (hasta = i; hasta < nodos->n && est_llana(&nodos->nodes[hasta]);) hasta++;
            est_decide(&est, nodos, i, hasta, dec);
        }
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
            if (sobra(nd)) break;
            char lit[64];
            formato_literal(nd->u.set.v & MASK, lit);
            fputs("    ", f);
            acc(e, nd->u.set.off);
            fprintf(f, " = %s;\n", lit);
            break;
        }
        case N_OUT:
            fputs("    BF_SALE(", f);
            acc(e, nd->u.outin.off);
            fputs(");\n", f);
            break;
        case N_IN:
            if (junta) est_olvida(&est, nd->u.outin.off);
            fputs("    { int c_ = BF_ENTRA(); ", f);
            acc(e, nd->u.outin.off);
            if (e->mas_uno) {
                fputs(" = (uint64_t)(c_ == EOF ? 0 : ((int)(unsigned char)c_ + 1)); }\n", f);
            } else {
                fputs(" = (uint64_t)(c_ == EOF ? 0 : (unsigned char)c_); }\n", f);
            }
            break;
        case N_NUC: {
            int64_t m = nd->u.op.io;
#define M_(k) (fputc(' ', f), acc(e, m + (k)))
#define T_(t) fputs(t, f)
#define Z_(k) do { if (!(nd->u.op.oo >> (k) & 1)) { M_(k); T_(" = 0;"); } } while (0)
            T_("    {");
            switch (nd->u.op.kind) {
            case NUC_MENOR:
                M_(0); T_(" ="); M_(0); T_(" <"); M_(1); T_(";");
                Z_(1); Z_(2); Z_(3);
                break;
            case NUC_DIV:
                T_(" uint64_t n_ ="); M_(0); T_(", d_ ="); M_(1);
                /* entre una potencia de dos basta desplazar; si d_ es constante,
                 * el compilador de C ya lo sabe */
                T_(", q_, r_; if (!__builtin_constant_p(d_) && !(d_ & (d_ - 1))) {"
                   " q_ = d_ ? n_ >> __builtin_ctzll(d_) : 0; r_ = n_ & (d_ - 1); }"
                   " else { q_ = d_ ? n_ / d_ : 0; r_ = n_ - q_ * d_; }");
                M_(6); T_(" = q_;"); M_(5); T_(" = r_;");
                M_(1); T_(" = d_ - r_;");
                Z_(0); Z_(2); Z_(3); Z_(4);
                break;
            case NUC_MUL:
                M_(2); T_(" ="); M_(0); T_(" *"); M_(1); T_(";");
                Z_(0); Z_(3);
                break;
            default:
                /* fuera de la cinta se aborta; el carril T va a cero */
                {
                char dato[64];
                T_(" uint64_t i_ ="); M_(0);
                if (e->absoluto) {
                    int64_t caben = m + 1 < 0 || m + 1 >= (int64_t)TAPE
                                    ? 0 : ((int64_t)TAPE - m - 1) / 2;
                    const Decide *q = junta ? &dec[i] : NULL;
                    if (q && q->nada) T_(";");
                    else if (q && (q->baja || q->ancho))
                        fprintf(f, "; if (i_ - %lldU >= %lldU) abort();", (long long)q->baja,
                                (long long)(caben - q->ancho));
                    else fprintf(f, "; if (i_ >= %lldU) abort();", (long long)caben);
                    snprintf(dato, sizeof dato, "tape[%lld + i_]", (long long)sitio_c(m + 1));
                } else {
                    fprintf(f, "; if (i_ >= (uint64_t)(tape + TAPE - (p + %lld) - 1) / 2)"
                               " abort();", (long long)m);
                    snprintf(dato, sizeof dato, "p[%lld + 2 * i_]", (long long)m + 1);
                }
                if (nd->u.op.kind == NUC_LEE) {
                    if (!junta || !dec[i].sin_t) { T_(" if ("); M_(2); T_(") abort();"); }
                    M_(0);
                    fprintf(f, " = %s;", dato);
                } else {
                    T_(" uint64_t v_ ="); M_(2); T_(";"); Z_(0); Z_(2);
                    fprintf(f, " %s = v_;", dato);
                }
                }
                break;
            }
            T_(" }\n");
#undef M_
#undef Z_
#undef T_
            break;
        }
        case N_CARGA:
            fputs("    { uint64_t *q_ = &", f);
            acc(e, nd->u.outin.off);
            if (e->absoluto)
                fprintf(f, "; if (%d || q_[-1]) abort(); for (;;) { "
                        "int c_ = BF_ENTRA(); if (q_ >= tape + %s) abort(); ",
                        nd->u.outin.off < 2, nd->u.outin.off & 1 ? "TAPE" : "TAPE / 2");
            else
                fputs("; if (q_ < tape + 2 || q_[-2]) abort(); for (;;) { "
                      "int c_ = BF_ENTRA(); if (q_ >= tape + TAPE) abort(); ", f);
            fputs("*q_ = (uint64_t)(c_ == EOF ? 0 : ", f);
            fputs(e->mas_uno ? "((int)(unsigned char)c_ + 1)"
                             : "(unsigned char)c_", f);
            fputs(e->absoluto ? "); if (!*q_) break; q_++; } }\n"
                              : "); if (!*q_) break; q_ += 2; } }\n", f);
            break;
        case N_IDX: {
            int64_t off = nd->u.idx.off;
            int tipo = nd->u.idx.tipo;
            int64_t K = nd->u.idx.k;
            int lado = nd->u.idx.lado;
            int64_t base;
            int64_t voff;
            if (junta) est.n = 0;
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
            fputs(lado == 'I' ? "uint64_t x_ = base_ - i_; " : "uint64_t x_ = base_ + i_; ", f);
            if (e->absoluto) fputs("x_ = x_ / 2 + x_ % 2 * (TAPE / 2); ", f);
            if (tipo == 'L') {
                acc(e, off);
                fputs(" = tape[x_]; }\n", f);
            } else {
                fputs("tape[x_] = ", f);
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
                    if (g_prom && iset_tiene(g_prom, off))
                        snprintf(varb, sizeof varb, off < 0 ? "rn%lld" : "r%lld",
                                 (long long)(off < 0 ? -off : off));
                    else
                        snprintf(varb, sizeof varb, "%s[%lld]",
                                 e->absoluto ? "tape" : "p",
                                 (long long)(e->absoluto ? sitio_c(off) : off));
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
                if (!nd->u.lin.queda) {
                    fputs("    ", f);
                    acc(e, off);
                    fputs(" = 0;\n", f);
                }
            } else {
                fputs("    { uint64_t v_ = ", f);
                acc(e, off);
                fputs(";\n", f);
                if (!nd->u.lin.queda) {
                    fputs("      ", f);
                    acc(e, off);
                    fputs(" = 0;\n", f);
                }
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
            } else if (kind == 5) {
                fputs("    ", f);
                acc(e, o3); fputs(" = (", f); acc(e, o1);
                fputs(" == ", f); acc(e, o2); fputs(") ? 1ULL : 0ULL;\n", f);
            } else if (kind < 0) {
                fputs("    ", f);
                acc(e, o3); fputs(" = (", f); acc(e, o1);
                fprintf(f, " == %lldULL) ? 1ULL : 0ULL;\n", (long long)(-1 - kind));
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
            if (e->absoluto) {
                int64_t b = bo < 0 ? 0 : bo >= (int64_t)TAPE ? (int64_t)TAPE - 1 : bo;
                int64_t tope = (kind & 2 ? b : (int64_t)TAPE - 1 - b) / 2;
                fprintf(f, "; if (i_ > %lldU) i_ = %lldU; ", (long long)tope, (long long)tope);
                if (!(kind & 1)) { acc(e, oo); fputs(" = ", f); }
                fprintf(f, "tape[%lldU %c i_]", (long long)sitio_c(b), kind & 2 ? '-' : '+');
                if (kind & 1) { fputs(" = ", f); acc(e, oo); }
                fputs("; }\n", f);
                break;
            }
            fputs("; int64_t b_ = ", f);
            fputs("(int64_t)(((uintptr_t)p >= (uintptr_t)tape && "
                  "(uintptr_t)p < (uintptr_t)(tape + TAPE)) ? "
                  "(uint64_t)(p - tape) : 0ULL) + (int64_t)(", f);
            fprintf(f, "%lld)", (long long)bo);
            fputs("; uint64_t base_ = (b_ < 0) ? 0ULL : "
                  "((uint64_t)b_ >= TAPE ? (uint64_t)(TAPE - 1) : (uint64_t)b_); ", f);
            fputs(kind & 2 ? "uint64_t max_i_ = base_ / 2ULL; "
                           : "uint64_t max_i_ = ((uint64_t)(TAPE - 1) - base_) / 2ULL; ", f);
            fputs("if (i_ > max_i_) i_ = max_i_; ", f);
            fputs(kind & 2 ? "uint64_t pos_ = base_ - 2ULL * i_; "
                           : "uint64_t pos_ = base_ + 2ULL * i_; ", f);
            if (!(kind & 1)) {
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
            if (e->absoluto) emitir_tira(e, nd);
            fputs(g_prom && !da_vueltas(nd)
                  ? "    if (" : "    while (", f);
            acc(e, nd->u.loop.off);
            fputs(") {\n", f);
            if (junta) {
                Estado antes = est_copia(&est);
                est_tras(&est, nd->u.loop.body);
                const Estado *fuera = g_estado;
                g_estado = da_vueltas(nd) ? &est : &antes;
                emitir_cuerpo(e, nd->u.loop.body);
                g_estado = fuera;
                free(antes.v); free(antes.r);
                est_pon(&est, nd->u.loop.off, 0, 0);
            } else emitir_cuerpo(e, nd->u.loop.body);
            fputs("    }\n", f);
            break;
        }
        case N_DYN: {
            fputs("    if (!BF_P_OK(p)) p = tape;\n", f);
            fputs("    while (p[0]) {\n", f);
            emitir_cuerpo(e, nd->u.dyn.body);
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
    free(est.v); free(est.r); free(dec);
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
        } else if ((argv[i][0] != '-' || !argv[i][1]) && !ruta) {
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
    if (getenv("BF2C_TROZO")) g_lim_trozo = strtoull(getenv("BF2C_TROZO"), 0, 10);
    if (getenv("BF2C_REGION")) g_lim_region = strtoull(getenv("BF2C_REGION"), 0, 10);
    double t0 = ahora_t();
    size_t n;
    uint8_t *buf;
    if (strcmp(ruta, "-") == 0) {
        buf = g_vent = xmalloc(VENTANA); n = 0; solo8_forzado = 1;
    } else buf = leer_fichero(ruta, &n);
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

    g_sin_juntar = getenv("BF2C_NO_JUNTA") != NULL;
    if (tiempos) fprintf(stderr, "bf2c: scan8 %.2fs\n", ahora_t()-t0);
    double t1 = ahora_t();
    PNodeVec *seq = tokenizar_con_indice(buf, n);
    if (tiempos) fprintf(stderr, "bf2c: tokenizar %.2fs\n", ahora_t()-t1);
    if (n_raw) munmap(buf, n_raw); else free(buf);
    if (tiempos && g_entrada) fprintf(stderr, "bf2c: %zu bytes por la tuberia\n", g_entrada);
    t1 = ahora_t();
    int absoluto = g_absoluto = sera_absoluto(seq);
    if (tiempos) fprintf(stderr, "bf2c: sera_absoluto %.2fs\n", ahora_t()-t1);
    NVec *nodos;
    int64_t fin_off;
    t1 = ahora_t();
    iset_init(&g_marcos, 16);
    iset_init(&g_vivas, 1 << 16);
    iset_init(&g_tes, 16);
    bajar(seq, 0, &nodos, &fin_off);
    if (tiempos) fprintf(stderr, "bf2c: bajar %.2fs\n", ahora_t()-t1);
    Memo memo;
    memo_init(&memo);
    t1 = ahora_t();
    NVec *opt = optimizar_ambito(nodos, 1, &memo);
    if (tiempos) fprintf(stderr, "bf2c: optimizar %.2fs (nodos %zu)\n", ahora_t()-t1, opt->n);

    if (absoluto && !getenv("BF2C_NO_SABE")) {
        t1 = ahora_t();
        Cuerpo *q = cuerpo_de(opt);
        Dato *cero = xcalloc(q->n + 1, sizeof *cero);
        for (size_t k = 0; k < q->n; k++) cero[k].sabe = 1;     /* la cinta */
        opt = conoce(q, cero)->out;
        if (!getenv("BF2C_NO_VIVE")) {
            q = cuerpo_de(opt);
            uint8_t *nada = xcalloc(q->n + 1, 1);
            opt = vivas(q, nada)->out;
        }
        if (tiempos) fprintf(stderr, "bf2c: conocer %.2fs (%zu cuerpos, %zu casillas)\n",
                             ahora_t()-t1, g_cp_n, q->n);
    }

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
    /* Salida con buffer propio: putchar cuesta una llamada (y un cerrojo) por
     * byte. Se vuelca al llenarse, antes de esperar
     * entrada y al acabar. */
    fputs("#define BF_SALE(c) do { extern unsigned char bf_sal[1 << 16]; "
          "extern size_t bf_nsal; extern void bf_vuelca(void); "
          "unsigned char o_ = (unsigned char)(c); bf_sal[bf_nsal++] = o_; "
          "if (bf_nsal == (1 << 16)) bf_vuelca(); } while (0)\n", f);
    fputs("unsigned char bf_sal[1 << 16];\n", f);
    fputs("size_t bf_nsal;\n", f);
    fputs("void bf_vuelca(void) {\n", f);
    fputs("    size_t k = 0;\n", f);
    fputs("    while (k < bf_nsal) {\n", f);
    fputs("        ssize_t n = write(1, bf_sal + k, bf_nsal - k);\n", f);
    fputs("        if (n < 0 && errno == EINTR) continue;\n", f);
    fputs("        if (n <= 0) _exit(1);\n", f);
    fputs("        k += (size_t)n;\n", f);
    fputs("    }\n", f);
    fputs("    bf_nsal = 0;\n", f);
    fputs("}\n", f);
    fputs("#define BF_ENTRA() ({ extern unsigned char bf_ent[1 << 16]; "
          "extern size_t bf_nent, bf_hent; int in_byte(void); "
          "bf_nent < bf_hent ? (int)bf_ent[bf_nent++] : in_byte(); })\n", f);
    fputs("unsigned char bf_ent[1 << 16];\n", f);
    fputs("size_t bf_nent, bf_hent;\n", f);
    fputs("int in_byte(void) {\n", f);
    fputs("    if (bf_nent >= bf_hent) {\n", f);
    fputs("        ssize_t n;\n", f);
    fputs("        bf_vuelca();\n", f);
    fputs("        do { n = read(0, bf_ent, sizeof bf_ent); } "
          "while (n < 0 && errno == EINTR);\n", f);
    fputs("        if (n <= 0) return EOF;\n", f);
    fputs("        bf_hent = (size_t)n;\n", f);
    fputs("        bf_nent = 0;\n", f);
    fputs("    }\n", f);
    fputs("    return bf_ent[bf_nent++];\n", f);
    fputs("}\n", f);
    fputs("uint64_t bf_tira(uint64_t *q, uint64_t n) {\n", f);
    fputs("    uint64_t k = 0;\n", f);
    fputs("    while (k < n) {\n", f);
    fputs("        size_t h = bf_hent - bf_nent;\n", f);
    fputs("        if (!h) {\n", f);
    fputs("            if (in_byte() == EOF) break;\n", f);
    fputs("            bf_nent--;\n", f);
    fputs("            continue;\n", f);
    fputs("        }\n", f);
    fputs("        if (h > n - k) h = (size_t)(n - k);\n", f);
    fprintf(f, "        for (size_t j = 0; j < h; j++) q[k + j] = (uint64_t)bf_ent[bf_nent + j]%s;\n",
            mas_uno ? " + 1" : "");
    fputs("        bf_nent += h;\n", f);
    fputs("        k += h;\n", f);
    fputs("    }\n", f);
    fputs("    return k;\n", f);
    fputs("}\n", f);
    fputs("int main(void) {\n", f);
    if (!absoluto) fputs("    uint64_t *p = tape;\n", f);
    Emisor e = {absoluto, mas_uno, f};
    t1 = ahora_t();
    g_sin_marcos = absoluto;
    cuenta_refs(opt);
    emitir_rec(&e, opt);
    if (tiempos) fprintf(stderr, "bf2c: emitir %.2fs\n", ahora_t()-t1);
    fputs("    bf_vuelca();\n", f);
    if (!absoluto) fputs("    (void)p;\n", f);
    else fputs("    (void)tape;\n", f);
    fputs("    return 0;\n", f);
    fputs("}\n", f);
    if (tiempos) fprintf(stderr, "bf2c: total %.2fs\n", ahora_t()-t0);
    if (fflush(f) != 0) {
        fprintf(stderr, "bf2c: error escribiendo salida\n");
        return 1;
    }
    return 0;
}
