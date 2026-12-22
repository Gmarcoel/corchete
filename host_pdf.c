/*
 * host_pdf.c: extraccion de paginas para PDFs que no caben en la cinta BF.
 *
 * El lector Brainfuck solo puede cargar PDF_MAX bytes de golpe.  Para PDFs
 * mayores (o con xref stream/ObjStm enormes) el host construye un PDF
 * virtual minimo con las paginas pedidas: conserva el diccionario de cada
 * pagina con las propiedades heredadas (/MediaBox, /CropBox, /Rotate,
 * /UserUnit, /Resources) ya incorporadas, copia el grafo de objetos
 * alcanzable desde /Contents y /Resources, y monta un arbol de paginas
 * equilibrado con los /Count originales para que el lector BF encuentre la
 * pagina en O(log N) sin recorrer arboles de paginas muy profundos.
 *
 * Todo el analisis (xref clasica o stream, ObjStm, Flate, diccionarios PDF)
 * se hace aqui en C y solo para preparar la entrada; el lector BF sigue
 * interpretando el contenido y rasterizando.  Si algo no se entiende, se
 * devuelve error y el host sigue con el PDF original.
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <errno.h>

/* ------------------------------------------------------------------ */
/* Buffer dinamico                                                     */
/* ------------------------------------------------------------------ */
typedef struct {
    unsigned char *p;
    size_t n, cap;
} VBuf;

static int vb_res(VBuf *b, size_t extra) {
    if (b->n + extra <= b->cap) return 0;
    size_t cap = b->cap ? b->cap : 4096;
    while (cap < b->n + extra) cap *= 2;
    unsigned char *q = (unsigned char *)realloc(b->p, cap);
    if (!q) return -1;
    b->p = q;
    b->cap = cap;
    return 0;
}

static int vb_add(VBuf *b, const void *d, size_t n) {
    if (n == 0) return 0;
    if (vb_res(b, n) != 0) return -1;
    memcpy(b->p + b->n, d, n);
    b->n += n;
    return 0;
}

static int vb_ch(VBuf *b, int c) {
    unsigned char x = (unsigned char)c;
    return vb_add(b, &x, 1);
}

static int vb_str(VBuf *b, const char *s) {
    return vb_add(b, s, strlen(s));
}

static int vb_fmt_u(VBuf *b, unsigned long v) {
    char tmp[32];
    int n = snprintf(tmp, sizeof tmp, "%lu", v);
    return vb_add(b, tmp, (size_t)n);
}

/* ------------------------------------------------------------------ */
/* Inflate (RFC 1950/1951) suficiente para xref streams y ObjStm        */
/* ------------------------------------------------------------------ */
typedef struct {
    const unsigned char *in;
    size_t n, pos;
    uint32_t bitbuf;
    int bitcnt;
    int err;
} HBits;

static int hb_bit(HBits *b) {
    if (b->bitcnt == 0) {
        if (b->pos >= b->n) { b->err = 1; return 0; }
        b->bitbuf = b->in[b->pos++];
        b->bitcnt = 8;
    }
    int v = b->bitbuf & 1;
    b->bitbuf >>= 1;
    b->bitcnt--;
    return v;
}

static int hb_bits(HBits *b, int n) {
    int v = 0;
    for (int i = 0; i < n; i++) v |= hb_bit(b) << i;
    return v;
}

typedef struct {
    int count[16];
    int symbol[288];
} HHuff;

static int huff_build(HHuff *h, const unsigned char *lens, int n) {
    memset(h->count, 0, sizeof h->count);
    for (int i = 0; i < n; i++) {
        if (lens[i] > 15) return -1;
        h->count[lens[i]]++;
    }
    if (h->count[0] == n) return 0;
    int left = 1;
    for (int len = 1; len <= 15; len++) {
        left <<= 1;
        left -= h->count[len];
        if (left < 0) return -1;
    }
    int offs[16];
    offs[1] = 0;
    for (int len = 1; len < 15; len++)
        offs[len + 1] = offs[len] + h->count[len];
    for (int i = 0; i < n; i++)
        if (lens[i]) h->symbol[offs[lens[i]]++] = i;
    return 0;
}

static int huff_decode(HBits *b, const HHuff *h) {
    int code = 0, first = 0, index = 0;
    for (int len = 1; len <= 15; len++) {
        code |= hb_bit(b);
        int count = h->count[len];
        if (code - count < first) return h->symbol[index + (code - first)];
        index += count;
        first += count;
        first <<= 1;
        code <<= 1;
        if (b->err) return -1;
    }
    b->err = 1;
    return -1;
}

static const unsigned short h_len_base[29] = {
    3,4,5,6,7,8,9,10,11,13,15,17,19,23,27,31,35,43,51,59,67,83,99,115,131,163,195,227,258
};
static const unsigned char h_len_ext[29] = {
    0,0,0,0,0,0,0,0,1,1,1,1,2,2,2,2,3,3,3,3,4,4,4,4,5,5,5,5,0
};
static const unsigned short h_dist_base[30] = {
    1,2,3,4,5,7,9,13,17,25,33,49,65,97,129,193,257,385,513,769,
    1025,1537,2049,3073,4097,6145,8193,12289,16385,24577
};
static const unsigned char h_dist_ext[30] = {
    0,0,0,0,1,1,2,2,3,3,4,4,5,5,6,6,7,7,8,8,9,9,10,10,11,11,12,12,13,13
};

static int h_inflate_codigos(HBits *b, VBuf *out, const HHuff *lit, const HHuff *dist) {
    for (;;) {
        int sym = huff_decode(b, lit);
        if (sym < 0) return -1;
        if (sym < 256) {
            if (vb_ch(out, sym) != 0) return -1;
        } else if (sym == 256) {
            return 0;
        } else {
            sym -= 257;
            if (sym >= 29) return -1;
            int len = h_len_base[sym] + hb_bits(b, h_len_ext[sym]);
            int ds = huff_decode(b, dist);
            if (ds < 0 || ds >= 30) return -1;
            int d = h_dist_base[ds] + hb_bits(b, h_dist_ext[ds]);
            if ((size_t)d > out->n) return -1;
            if (vb_res(out, (size_t)len) != 0) return -1;
            for (int i = 0; i < len; i++) {
                out->p[out->n] = out->p[out->n - (size_t)d];
                out->n++;
            }
        }
    }
}

static int h_inflate_zlib(const unsigned char *src, size_t n, VBuf *out) {
    HBits b;
    memset(&b, 0, sizeof b);
    b.in = src; b.n = n;
    /* cabecera zlib: CMF/FLG con (CMF*256+FLG)%31 == 0 */
    int zlib = 0;
    if (n >= 2 && (src[0] & 0x0f) == 8 && ((src[0] * 256 + src[1]) % 31) == 0) {
        b.pos = 2; zlib = 1;
    }
    (void)zlib;
    int final = 0;
    while (!final) {
        final = hb_bit(&b);
        int tipo = hb_bits(&b, 2);
        if (b.err) return -1;
        if (tipo == 0) {
            /* bloque almacenado: alinear a byte */
            b.bitcnt = 0;
            if (b.pos + 4 > b.n) return -1;
            unsigned len = (unsigned)b.in[b.pos] | ((unsigned)b.in[b.pos+1] << 8);
            unsigned nlen = (unsigned)b.in[b.pos+2] | ((unsigned)b.in[b.pos+3] << 8);
            b.pos += 4;
            if ((len ^ 0xffffu) != nlen) return -1;
            if (b.pos + len > b.n) return -1;
            if (vb_add(out, b.in + b.pos, len) != 0) return -1;
            b.pos += len;
        } else if (tipo == 1) {
            unsigned char lens[288 + 32];
            int i;
            for (i = 0; i < 144; i++) lens[i] = 8;
            for (; i < 256; i++) lens[i] = 9;
            for (; i < 280; i++) lens[i] = 7;
            for (; i < 288; i++) lens[i] = 8;
            HHuff lit, dist;
            if (huff_build(&lit, lens, 288) != 0) return -1;
            for (i = 0; i < 32; i++) lens[i] = 5;
            if (huff_build(&dist, lens, 32) != 0) return -1;
            if (h_inflate_codigos(&b, out, &lit, &dist) != 0) return -1;
        } else if (tipo == 2) {
            int hlit = hb_bits(&b, 5) + 257;
            int hdist = hb_bits(&b, 5) + 1;
            int hclen = hb_bits(&b, 4) + 4;
            if (b.err || hlit > 286 || hdist > 30) return -1;
            static const unsigned char orden[19] = {
                16,17,18,0,8,7,9,6,10,5,11,4,12,3,13,2,14,1,15
            };
            unsigned char cl[19];
            memset(cl, 0, sizeof cl);
            for (int i = 0; i < hclen; i++) cl[orden[i]] = (unsigned char)hb_bits(&b, 3);
            HHuff hcl;
            if (huff_build(&hcl, cl, 19) != 0) return -1;
            unsigned char lens[286 + 30];
            int total = hlit + hdist;
            int idx = 0;
            while (idx < total) {
                int sym = huff_decode(&b, &hcl);
                if (sym < 0) return -1;
                if (sym < 16) {
                    lens[idx++] = (unsigned char)sym;
                } else {
                    int rep = 0, val = 0;
                    if (sym == 16) {
                        if (idx == 0) return -1;
                        val = lens[idx - 1];
                        rep = 3 + hb_bits(&b, 2);
                    } else if (sym == 17) {
                        rep = 3 + hb_bits(&b, 3);
                    } else {
                        rep = 11 + hb_bits(&b, 7);
                    }
                    if (b.err || idx + rep > total) return -1;
                    while (rep--) lens[idx++] = (unsigned char)val;
                }
            }
            HHuff lit, dist;
            if (huff_build(&lit, lens, hlit) != 0) return -1;
            if (huff_build(&dist, lens + hlit, hdist) != 0) return -1;
            if (h_inflate_codigos(&b, out, &lit, &dist) != 0) return -1;
        } else {
            return -1;
        }
        if (b.err) return -1;
        if (out->n > (size_t)512 * 1024 * 1024) return -1;
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* Parser PDF minimo                                                   */
/* ------------------------------------------------------------------ */
typedef struct {
    uint8_t tipo;       /* 1 offset directo, 2 objstm, 0 libre, 255 desconocido */
    uint64_t f1;
    uint32_t f2;
} HXEnt;

typedef struct {
    uint32_t num;
    unsigned char *datos;
    size_t len;
    uint32_t first, n;
    uint32_t *nums;
    uint32_t *offs;
} HOStm;

typedef struct {
    int fd;
    long long tam;
    HXEnt *xref;
    uint32_t xsize;
    uint64_t root;
    int *stm_map;
    HOStm *stms;
    int n_stms, cap_stms;
} HPDF;

enum { OT_NULL, OT_BOOL, OT_NUM, OT_NAME, OT_STR, OT_ARR, OT_DICT, OT_REF, OT_STREAM };

typedef struct HObj HObj;
typedef struct {
    unsigned char *k;
    size_t klen;
    HObj *v;
} HPar;

struct HObj {
    int type;
    unsigned char *raw;
    size_t rawlen;
    HObj **items;
    size_t n;
    HPar *pairs;
    int ref_num, ref_gen;
    HObj *dict;
    unsigned char *data;
    size_t datalen;
};

typedef struct {
    const unsigned char *p;
    size_t n, i;
    int err;
} HLex;

static int h_ws(unsigned char c) {
    return c == 0 || c == 9 || c == 10 || c == 12 || c == 13 || c == 32;
}

static int h_delim(unsigned char c) {
    return h_ws(c) || c == '(' || c == ')' || c == '<' || c == '>' ||
           c == '[' || c == ']' || c == '{' || c == '}' || c == '/' || c == '%';
}

static void hl_skip(HLex *l) {
    while (l->i < l->n) {
        unsigned char c = l->p[l->i];
        if (h_ws(c)) { l->i++; continue; }
        if (c == '%') {
            while (l->i < l->n && l->p[l->i] != '\n' && l->p[l->i] != '\r') l->i++;
            continue;
        }
        break;
    }
}

static HObj *h_nuevo(int tipo) {
    HObj *o = (HObj *)calloc(1, sizeof *o);
    if (o) o->type = tipo;
    return o;
}

static void h_libera(HObj *o) {
    if (!o) return;
    if (o->type == OT_ARR) {
        for (size_t i = 0; i < o->n; i++) h_libera(o->items[i]);
        free(o->items);
    } else if (o->type == OT_DICT) {
        for (size_t i = 0; i < o->n; i++) {
            free(o->pairs[i].k);
            h_libera(o->pairs[i].v);
        }
        free(o->pairs);
    } else if (o->type == OT_STREAM) {
        h_libera(o->dict);
        free(o->data);
    }
    free(o->raw);
    free(o);
}

static unsigned char *h_dup(const unsigned char *p, size_t n) {
    unsigned char *q = (unsigned char *)malloc(n + 1);
    if (!q) return NULL;
    if (n) memcpy(q, p, n);
    q[n] = 0;
    return q;
}

static HObj *h_parse_valor(HLex *l, int prof);

static HObj *h_parse_dict(HLex *l, int prof) {
    HObj *d = h_nuevo(OT_DICT);
    if (!d) { l->err = 1; return NULL; }
    l->i += 2;
    for (;;) {
        hl_skip(l);
        if (l->i + 1 < l->n && l->p[l->i] == '>' && l->p[l->i+1] == '>') {
            l->i += 2;
            return d;
        }
        if (l->i >= l->n || l->p[l->i] != '/') { l->err = 1; h_libera(d); return NULL; }
        size_t k0 = l->i++;
        while (l->i < l->n && !h_delim(l->p[l->i])) l->i++;
        size_t klen = l->i - k0;
        unsigned char *k = h_dup(l->p + k0, klen);
        if (!k) { l->err = 1; h_libera(d); return NULL; }
        HObj *v = h_parse_valor(l, prof + 1);
        if (!v) { free(k); h_libera(d); l->err = 1; return NULL; }
        HPar *np = (HPar *)realloc(d->pairs, (d->n + 1) * sizeof *np);
        if (!np) { free(k); h_libera(v); h_libera(d); l->err = 1; return NULL; }
        d->pairs = np;
        d->pairs[d->n].k = k;
        d->pairs[d->n].klen = klen;
        d->pairs[d->n].v = v;
        d->n++;
    }
}

static HObj *h_parse_array(HLex *l, int prof) {
    HObj *a = h_nuevo(OT_ARR);
    if (!a) { l->err = 1; return NULL; }
    l->i++;
    for (;;) {
        hl_skip(l);
        if (l->i >= l->n) { l->err = 1; h_libera(a); return NULL; }
        if (l->p[l->i] == ']') { l->i++; return a; }
        HObj *v = h_parse_valor(l, prof + 1);
        if (!v) { l->err = 1; h_libera(a); return NULL; }
        HObj **ni = (HObj **)realloc(a->items, (a->n + 1) * sizeof *ni);
        if (!ni) { h_libera(v); h_libera(a); l->err = 1; return NULL; }
        a->items = ni;
        a->items[a->n++] = v;
    }
}

static int h_es_entero(const unsigned char *p, size_t n) {
    if (!n) return 0;
    size_t i = 0;
    if (p[0] == '+' || p[0] == '-') i++;
    if (i >= n) return 0;
    for (; i < n; i++) if (p[i] < '0' || p[i] > '9') return 0;
    return 1;
}

static long long h_a_ent(const unsigned char *p, size_t n) {
    char tmp[64];
    if (n >= sizeof tmp) return 0;
    memcpy(tmp, p, n); tmp[n] = 0;
    return strtoll(tmp, NULL, 10);
}

static HObj *h_parse_num_o_ref(HLex *l) {
    size_t p0 = l->i;
    while (l->i < l->n && !h_delim(l->p[l->i])) l->i++;
    size_t len = l->i - p0;
    if (!len) { l->err = 1; return NULL; }
    /* posible referencia N G R */
    if (h_es_entero(l->p + p0, len)) {
        size_t save = l->i;
        HLex tmp = *l;
        hl_skip(&tmp);
        size_t q0 = tmp.i;
        while (tmp.i < tmp.n && !h_delim(tmp.p[tmp.i])) tmp.i++;
        size_t qlen = tmp.i - q0;
        if (qlen && h_es_entero(tmp.p + q0, qlen)) {
            hl_skip(&tmp);
            if (tmp.i < tmp.n && tmp.p[tmp.i] == 'R' &&
                (tmp.i + 1 >= tmp.n || h_delim(tmp.p[tmp.i+1]))) {
                HObj *o = h_nuevo(OT_REF);
                if (!o) { l->err = 1; return NULL; }
                o->ref_num = (int)h_a_ent(l->p + p0, len);
                o->ref_gen = (int)h_a_ent(tmp.p + q0, qlen);
                l->i = tmp.i + 1;
                return o;
            }
        }
        l->i = save;
    }
    HObj *o = h_nuevo(OT_NUM);
    if (!o) { l->err = 1; return NULL; }
    o->raw = h_dup(l->p + p0, len);
    o->rawlen = len;
    if (!o->raw) { l->err = 1; h_libera(o); return NULL; }
    return o;
}

static HObj *h_parse_nombre(HLex *l) {
    size_t p0 = l->i++;
    while (l->i < l->n && !h_delim(l->p[l->i])) l->i++;
    HObj *o = h_nuevo(OT_NAME);
    if (!o) { l->err = 1; return NULL; }
    o->raw = h_dup(l->p + p0, l->i - p0);
    o->rawlen = l->i - p0;
    if (!o->raw) { l->err = 1; h_libera(o); return NULL; }
    return o;
}

static HObj *h_parse_cadena(HLex *l, int hex) {
    size_t p0 = l->i;
    if (!hex) {
        int nivel = 0;
        while (l->i < l->n) {
            unsigned char c = l->p[l->i++];
            if (c == '\\') { if (l->i < l->n) l->i++; continue; }
            if (c == '(') nivel++;
            else if (c == ')') { nivel--; if (nivel == 0) break; }
        }
        if (nivel != 0) { l->err = 1; return NULL; }
    } else {
        l->i++; /* < */
        while (l->i < l->n && l->p[l->i] != '>') l->i++;
        if (l->i >= l->n) { l->err = 1; return NULL; }
        l->i++;
    }
    HObj *o = h_nuevo(OT_STR);
    if (!o) { l->err = 1; return NULL; }
    o->raw = h_dup(l->p + p0, l->i - p0);
    o->rawlen = l->i - p0;
    if (!o->raw) { l->err = 1; h_libera(o); return NULL; }
    return o;
}

static HObj *h_parse_valor(HLex *l, int prof) {
    if (prof > 128) { l->err = 1; return NULL; }
    hl_skip(l);
    if (l->i >= l->n) { l->err = 1; return NULL; }
    unsigned char c = l->p[l->i];
    if (c == '<' && l->i + 1 < l->n && l->p[l->i+1] == '<') return h_parse_dict(l, prof);
    if (c == '<') return h_parse_cadena(l, 1);
    if (c == '[') return h_parse_array(l, prof);
    if (c == '(') return h_parse_cadena(l, 0);
    if (c == '/') return h_parse_nombre(l);
    if (c == '+' || c == '-' || c == '.' || (c >= '0' && c <= '9'))
        return h_parse_num_o_ref(l);
    /* palabra clave */
    size_t p0 = l->i;
    while (l->i < l->n && !h_delim(l->p[l->i])) l->i++;
    size_t len = l->i - p0;
    if (!len) { l->err = 1; return NULL; }
    HObj *o = h_nuevo(OT_NULL);
    if (!o) { l->err = 1; return NULL; }
    o->raw = h_dup(l->p + p0, len);
    o->rawlen = len;
    if (!o->raw) { l->err = 1; h_libera(o); return NULL; }
    if (len == 4 && !memcmp(l->p + p0, "true", 4)) o->type = OT_BOOL;
    else if (len == 5 && !memcmp(l->p + p0, "false", 5)) o->type = OT_BOOL;
    else if (len == 4 && !memcmp(l->p + p0, "null", 4)) o->type = OT_NULL;
    else { o->type = OT_NUM; }
    return o;
}

static HObj *h_clonar(HObj *o) {
    if (!o) return NULL;
    HObj *n = h_nuevo(o->type);
    if (!n) return NULL;
    if (o->raw) {
        n->raw = h_dup(o->raw, o->rawlen);
        n->rawlen = o->rawlen;
        if (!n->raw) { h_libera(n); return NULL; }
    }
    n->ref_num = o->ref_num;
    n->ref_gen = o->ref_gen;
    if (o->type == OT_ARR) {
        for (size_t i = 0; i < o->n; i++) {
            HObj *v = h_clonar(o->items[i]);
            if (!v) { h_libera(n); return NULL; }
            HObj **ni = (HObj **)realloc(n->items, (n->n + 1) * sizeof *ni);
            if (!ni) { h_libera(v); h_libera(n); return NULL; }
            n->items = ni; n->items[n->n++] = v;
        }
    } else if (o->type == OT_DICT) {
        for (size_t i = 0; i < o->n; i++) {
            HObj *v = h_clonar(o->pairs[i].v);
            if (!v) { h_libera(n); return NULL; }
            unsigned char *k = h_dup(o->pairs[i].k, o->pairs[i].klen);
            if (!k) { h_libera(v); h_libera(n); return NULL; }
            HPar *np = (HPar *)realloc(n->pairs, (n->n + 1) * sizeof *np);
            if (!np) { free(k); h_libera(v); h_libera(n); return NULL; }
            n->pairs = np;
            n->pairs[n->n].k = k;
            n->pairs[n->n].klen = o->pairs[i].klen;
            n->pairs[n->n].v = v;
            n->n++;
        }
    } else if (o->type == OT_STREAM) {
        n->dict = h_clonar(o->dict);
        if (!n->dict) { h_libera(n); return NULL; }
        n->data = (unsigned char *)malloc(o->datalen ? o->datalen : 1);
        if (!n->data) { h_libera(n); return NULL; }
        if (o->datalen) memcpy(n->data, o->data, o->datalen);
        n->datalen = o->datalen;
    }
    return n;
}

/* Busca una clave en un diccionario comparando el nombre decodificado. */
static int h_nombre_igual(const unsigned char *raw, size_t n, const char *clave) {
    size_t i = 0, j = 0;
    if (n == 0 || raw[0] != '/') return 0;
    i = 1;
    while (i < n && clave[j]) {
        unsigned char c = raw[i];
        if (c == '#' && i + 2 < n) {
            int hi = raw[i+1], lo = raw[i+2];
            int v = 0;
            if (hi >= '0' && hi <= '9') v = (hi - '0') << 4;
            else if (hi >= 'A' && hi <= 'F') v = (hi - 'A' + 10) << 4;
            else if (hi >= 'a' && hi <= 'f') v = (hi - 'a' + 10) << 4;
            else break;
            if (lo >= '0' && lo <= '9') v |= lo - '0';
            else if (lo >= 'A' && lo <= 'F') v |= lo - 'A' + 10;
            else if (lo >= 'a' && lo <= 'f') v |= lo - 'a' + 10;
            else break;
            c = (unsigned char)v;
            i += 3;
        } else i++;
        if (c != (unsigned char)clave[j]) return 0;
        j++;
    }
    return clave[j] == 0 && i == n;
}

static HObj *h_dict_get(HObj *d, const char *clave) {
    if (!d || d->type != OT_DICT) return NULL;
    for (size_t i = 0; i < d->n; i++)
        if (h_nombre_igual(d->pairs[i].k, d->pairs[i].klen, clave))
            return d->pairs[i].v;
    return NULL;
}

static int h_dict_quitar(HObj *d, const char *clave) {
    if (!d || d->type != OT_DICT) return 0;
    for (size_t i = 0; i < d->n; i++) {
        if (h_nombre_igual(d->pairs[i].k, d->pairs[i].klen, clave)) {
            free(d->pairs[i].k);
            h_libera(d->pairs[i].v);
            for (size_t j = i + 1; j < d->n; j++) d->pairs[j-1] = d->pairs[j];
            d->n--;
            return 1;
        }
    }
    return 0;
}

static int h_dict_set(HObj *d, const char *clave, HObj *val) {
    if (!d || d->type != OT_DICT) return -1;
    for (size_t i = 0; i < d->n; i++) {
        if (h_nombre_igual(d->pairs[i].k, d->pairs[i].klen, clave)) {
            h_libera(d->pairs[i].v);
            d->pairs[i].v = val;
            return 0;
        }
    }
    size_t kl = strlen(clave) + 1;
    unsigned char *k = (unsigned char *)malloc(kl);
    if (!k) return -1;
    k[0] = '/'; memcpy(k + 1, clave, kl - 1);
    HPar *np = (HPar *)realloc(d->pairs, (d->n + 1) * sizeof *np);
    if (!np) { free(k); return -1; }
    d->pairs = np;
    d->pairs[d->n].k = k;
    d->pairs[d->n].klen = kl;
    d->pairs[d->n].v = val;
    d->n++;
    return 0;
}

static int h_a_int(HObj *o, long long *out) {
    if (!o || o->type != OT_NUM || !o->raw) return -1;
    if (!h_es_entero(o->raw, o->rawlen)) {
        /* aceptar decimal entero tipo 1.0 */
        char tmp[64];
        if (o->rawlen >= sizeof tmp) return -1;
        memcpy(tmp, o->raw, o->rawlen); tmp[o->rawlen] = 0;
        char *fin = NULL;
        double v = strtod(tmp, &fin);
        if (!fin || *fin) return -1;
        *out = (long long)v;
        return 0;
    }
    *out = h_a_ent(o->raw, o->rawlen);
    return 0;
}

/* ------------------------------------------------------------------ */
/* Carga de xref/objetos                                               */
/* ------------------------------------------------------------------ */
static int hp_pread(HPDF *hp, long long off, void *buf, size_t n) {
    unsigned char *p = (unsigned char *)buf;
    size_t hecho = 0;
    while (hecho < n) {
        ssize_t r = pread(hp->fd, p + hecho, n - hecho, (off_t)(off + (long long)hecho));
        if (r < 0) { if (errno == EINTR) continue; return -1; }
        if (r == 0) break;
        hecho += (size_t)r;
    }
    if (hecho < n) memset(p + hecho, 0, n - hecho);
    return 0;
}

static int hp_xref_reserva(HPDF *hp, uint32_t n) {
    if (n <= hp->xsize) return 0;
    HXEnt *q = (HXEnt *)realloc(hp->xref, (size_t)n * sizeof *q);
    if (!q) return -1;
    hp->xref = q;
    for (uint32_t i = hp->xsize; i < n; i++) {
        hp->xref[i].tipo = 255;
        hp->xref[i].f1 = 0;
        hp->xref[i].f2 = 0;
    }
    hp->xsize = n;
    return 0;
}

static void hp_xref_pon(HPDF *hp, uint32_t num, uint8_t tipo, uint64_t f1, uint32_t f2) {
    if (num >= hp->xsize) return;
    if (hp->xref[num].tipo != 255) return; /* la revision mas nueva manda */
    hp->xref[num].tipo = tipo;
    hp->xref[num].f1 = f1;
    hp->xref[num].f2 = f2;
}

static int hp_parse_num_tok(const unsigned char *p, size_t n, size_t *pos, long long *out) {
    size_t i = *pos;
    while (i < n && h_ws(p[i])) i++;
    if (i >= n) return -1;
    size_t s = i;
    if (p[i] == '+' || p[i] == '-') i++;
    while (i < n && p[i] >= '0' && p[i] <= '9') i++;
    if (i == s) return -1;
    *out = h_a_ent(p + s, i - s);
    *pos = i;
    return 0;
}

static int hp_buscar_startxref(HPDF *hp, long long *out) {
    size_t n = hp->tam > 4096 ? 4096 : (size_t)hp->tam;
    if (!n) return -1;
    unsigned char *buf = (unsigned char *)malloc(n);
    if (!buf) return -1;
    long long base = hp->tam - (long long)n;
    if (hp_pread(hp, base, buf, n) != 0) { free(buf); return -1; }
    for (size_t i = n; i > 0; i--) {
        if (i >= 9 && !memcmp(buf + i - 9, "startxref", 9)) {
            size_t pos = i;
            long long v = 0;
            if (hp_parse_num_tok(buf, n, &pos, &v) == 0 && v >= 0 && v < hp->tam) {
                *out = v; free(buf); return 0;
            }
        }
    }
    free(buf);
    return -1;
}

static int hp_parse_trailer_dict(HPDF *hp, const unsigned char *buf, size_t n, size_t pos,
                                 uint64_t *root_out, long long *prev_out, long long *xstm_out) {
    HLex l = { buf, n, pos, 0 };
    hl_skip(&l);
    if (l.i + 1 >= l.n || l.p[l.i] != '<' || l.p[l.i+1] != '<') return -1;
    HObj *d = h_parse_dict(&l, 0);
    if (!d || l.err) { h_libera(d); return -1; }
    (void)hp;
    HObj *r = h_dict_get(d, "Root");
    if (r && r->type == OT_REF) *root_out = (uint64_t)r->ref_num;
    HObj *pv = h_dict_get(d, "Prev");
    long long x;
    if (pv && h_a_int(pv, &x) == 0) *prev_out = x;
    HObj *xs = h_dict_get(d, "XRefStm");
    if (xs && h_a_int(xs, &x) == 0) *xstm_out = x;
    h_libera(d);
    return 0;
}

static int hp_filtro_flate(HObj *dict) {
    HObj *f = h_dict_get(dict, "Filter");
    if (!f) return 0;
    if (f->type == OT_NAME) {
        return (f->rawlen == 12 && !memcmp(f->raw + 1, "FlateDecode", 11)) ||
               (f->rawlen == 3 && !memcmp(f->raw + 1, "Fl", 2));
    }
    if (f->type == OT_ARR && f->n >= 1 && f->items[0]->type == OT_NAME) {
        HObj *x = f->items[0];
        return (x->rawlen == 12 && !memcmp(x->raw + 1, "FlateDecode", 11)) ||
               (x->rawlen == 3 && !memcmp(x->raw + 1, "Fl", 2));
    }
    return 0;
}

/* Procesa un objeto xref stream en `off`. */
static int hp_leer_xref_stream(HPDF *hp, long long off, uint64_t *root_out,
                               long long *prev_out, long long *xstm_out) {
    size_t cap = 65536;
    if (off < 0 || off >= hp->tam) return -1;
    if ((long long)cap > hp->tam - off) cap = (size_t)(hp->tam - off);
    unsigned char *buf = (unsigned char *)malloc(cap + 1);
    if (!buf) return -1;
    if (hp_pread(hp, off, buf, cap) != 0) { free(buf); return -1; }
    HLex l = { buf, cap, 0, 0 };
    long long num, gen;
    size_t pos = 0;
    if (hp_parse_num_tok(buf, cap, &pos, &num) != 0) { free(buf); return -1; }
    if (hp_parse_num_tok(buf, cap, &pos, &gen) != 0) { free(buf); return -1; }
    while (pos < cap && h_ws(buf[pos])) pos++;
    if (pos + 3 > cap || memcmp(buf + pos, "obj", 3)) { free(buf); return -1; }
    l.i = pos + 3;
    hl_skip(&l);
    if (l.i + 1 >= l.n || buf[l.i] != '<' || buf[l.i+1] != '<') { free(buf); return -1; }
    HObj *dict = h_parse_dict(&l, 0);
    if (!dict || l.err) { h_libera(dict); free(buf); return -1; }
    /* trailer: Root/Prev/XRefStm del propio diccionario */
    HObj *r = h_dict_get(dict, "Root");
    if (r && r->type == OT_REF) *root_out = (uint64_t)r->ref_num;
    long long x;
    HObj *pv = h_dict_get(dict, "Prev");
    if (pv && h_a_int(pv, &x) == 0) *prev_out = x;
    HObj *xs = h_dict_get(dict, "XRefStm");
    if (xs && h_a_int(xs, &x) == 0) *xstm_out = x;
    /* localizar stream */
    hl_skip(&l);
    if (l.i + 6 > l.n || memcmp(buf + l.i, "stream", 6)) { h_libera(dict); free(buf); return -1; }
    l.i += 6;
    if (l.i < l.n && buf[l.i] == '\r') l.i++;
    if (l.i < l.n && buf[l.i] == '\n') l.i++;
    long long data_abs = off + (long long)l.i;
    long long largo = 0;
    HObj *lo = h_dict_get(dict, "Length");
    if (!lo || h_a_int(lo, &largo) != 0 || largo < 0) { h_libera(dict); free(buf); return -1; }
    unsigned char *crudo = (unsigned char *)malloc((size_t)largo ? (size_t)largo : 1);
    if (!crudo) { h_libera(dict); free(buf); return -1; }
    if (largo && hp_pread(hp, data_abs, crudo, (size_t)largo) != 0) {
        free(crudo); h_libera(dict); free(buf); return -1;
    }
    VBuf dec = {0};
    int ok = -1;
    if (hp_filtro_flate(dict)) {
        if (h_inflate_zlib(crudo, (size_t)largo, &dec) == 0) ok = 0;
    } else {
        if (vb_add(&dec, crudo, (size_t)largo) == 0) ok = 0;
    }
    free(crudo);
    if (ok != 0) { free(dec.p); h_libera(dict); free(buf); return -1; }
    /* W */
    HObj *w = h_dict_get(dict, "W");
    long long w0 = 0, w1 = 0, w2 = 0;
    if (!w || w->type != OT_ARR || w->n != 3 ||
        h_a_int(w->items[0], &w0) || h_a_int(w->items[1], &w1) ||
        h_a_int(w->items[2], &w2) || w0 < 0 || w1 < 0 || w2 < 0 ||
        w0 > 8 || w1 > 8 || w2 > 8) {
        free(dec.p); h_libera(dict); free(buf); return -1;
    }
    long long size = 0;
    HObj *so = h_dict_get(dict, "Size");
    if (!so || h_a_int(so, &size) != 0 || size < 0 || size > 16000000) {
        free(dec.p); h_libera(dict); free(buf); return -1;
    }
    if (hp_xref_reserva(hp, (uint32_t)size + 1) != 0) {
        free(dec.p); h_libera(dict); free(buf); return -1;
    }
    long long idx[16];
    int nidx = 0;
    HObj *io = h_dict_get(dict, "Index");
    if (io && io->type == OT_ARR && io->n >= 2 && io->n % 2 == 0 && io->n <= 16) {
        for (size_t i = 0; i < io->n; i++) {
            if (h_a_int(io->items[i], &idx[i]) != 0) { nidx = 0; break; }
            nidx++;
        }
    }
    if (nidx == 0) { idx[0] = 0; idx[1] = size; nidx = 2; }
    size_t row = (size_t)(w0 + w1 + w2);
    size_t posd = 0;
    if (row == 0) { free(dec.p); h_libera(dict); free(buf); return -1; }
    for (int k = 0; k + 1 < nidx; k += 2) {
        long long ini = idx[k], cnt = idx[k+1];
        if (ini < 0 || cnt < 0 || ini + cnt > size) { free(dec.p); h_libera(dict); free(buf); return -1; }
        for (long long j = 0; j < cnt; j++) {
            if (posd + row > dec.n) break;
            uint64_t campos[3] = {1, 0, 0};
            size_t p = posd;
            long long anchos[3] = {w0, w1, w2};
            for (int c = 0; c < 3; c++) {
                if (anchos[c] == 0) { if (c == 0) campos[0] = 1; continue; }
                uint64_t v = 0;
                for (long long b = 0; b < anchos[c]; b++) v = (v << 8) | dec.p[p++];
                campos[c] = v;
            }
            posd += row;
            uint32_t onum = (uint32_t)(ini + j);
            if (campos[0] == 1) hp_xref_pon(hp, onum, 1, campos[1], (uint32_t)campos[2]);
            else if (campos[0] == 2) hp_xref_pon(hp, onum, 2, campos[1], (uint32_t)campos[2]);
            else if (campos[0] == 0) hp_xref_pon(hp, onum, 0, 0, 0);
        }
    }
    free(dec.p);
    h_libera(dict);
    free(buf);
    return 0;
}

static int hp_leer_xref_clasica(HPDF *hp, long long off, uint64_t *root_out,
                                long long *prev_out, long long *xstm_out) {
    /* leer una ventana; las xref clasicas de PDFs grandes pueden ser enormes,
       pero solo nos interesan las que caben en el PDF original */
    size_t cap = 1 << 20;
    if (off < 0 || off >= hp->tam) return -1;
    if ((long long)cap > hp->tam - off) cap = (size_t)(hp->tam - off);
    unsigned char *buf = (unsigned char *)malloc(cap + 1);
    if (!buf) return -1;
    if (hp_pread(hp, off, buf, cap) != 0) { free(buf); return -1; }
    size_t pos = 0;
    while (pos < cap && h_ws(buf[pos])) pos++;
    if (pos + 4 > cap || memcmp(buf + pos, "xref", 4)) { free(buf); return -1; }
    pos += 4;
    for (;;) {
        while (pos < cap && h_ws(buf[pos])) pos++;
        if (pos >= cap) break;
        if (pos + 7 <= cap && !memcmp(buf + pos, "trailer", 7)) {
            hp_parse_trailer_dict(hp, buf, cap, pos + 7, root_out, prev_out, xstm_out);
            free(buf);
            return 0;
        }
        long long ini, cnt;
        if (hp_parse_num_tok(buf, cap, &pos, &ini) != 0) { free(buf); return -1; }
        if (hp_parse_num_tok(buf, cap, &pos, &cnt) != 0) { free(buf); return -1; }
        if (ini < 0 || cnt < 0 || cnt > 10000000) { free(buf); return -1; }
        if (hp_xref_reserva(hp, (uint32_t)(ini + cnt) + 1) != 0) { free(buf); return -1; }
        for (long long j = 0; j < cnt; j++) {
            while (pos < cap && h_ws(buf[pos])) pos++;
            long long o, g;
            if (hp_parse_num_tok(buf, cap, &pos, &o) != 0) { free(buf); return -1; }
            if (hp_parse_num_tok(buf, cap, &pos, &g) != 0) { free(buf); return -1; }
            while (pos < cap && h_ws(buf[pos])) pos++;
            if (pos >= cap) { free(buf); return -1; }
            char flag = (char)buf[pos++];
            if (flag == 'n') hp_xref_pon(hp, (uint32_t)(ini + j), 1, (uint64_t)o, (uint32_t)g);
            else hp_xref_pon(hp, (uint32_t)(ini + j), 0, 0, 0);
        }
    }
    free(buf);
    return 0;
}

static int hp_cargar_xref(HPDF *hp) {
    long long off = 0;
    if (hp_buscar_startxref(hp, &off) != 0) return -1;
    long long visitados[64];
    int nvis = 0;
    for (int paso = 0; paso < 32 && off >= 0 && off < hp->tam; paso++) {
        int repetido = 0;
        for (int i = 0; i < nvis; i++) if (visitados[i] == off) repetido = 1;
        if (repetido) break;
        if (nvis < 64) visitados[nvis++] = off;
        size_t cap = 1024;
        if ((long long)cap > hp->tam - off) cap = (size_t)(hp->tam - off);
        unsigned char *buf = (unsigned char *)malloc(cap + 1);
        if (!buf) return -1;
        if (hp_pread(hp, off, buf, cap) != 0) { free(buf); return -1; }
        size_t pos = 0;
        while (pos < cap && h_ws(buf[pos])) pos++;
        int es_clasica = (pos + 4 <= cap && !memcmp(buf + pos, "xref", 4));
        free(buf);
        uint64_t root = 0;
        long long prev = -1, xstm = -1;
        int r;
        if (es_clasica) r = hp_leer_xref_clasica(hp, off, &root, &prev, &xstm);
        else r = hp_leer_xref_stream(hp, off, &root, &prev, &xstm);
        if (r != 0) return -1;
        if (root && !hp->root) hp->root = root;
        if (xstm >= 0 && xstm != off) {
            uint64_t r2 = 0; long long p2 = -1, x2 = -1;
            if (hp_leer_xref_stream(hp, xstm, &r2, &p2, &x2) == 0 && r2 && !hp->root)
                hp->root = r2;
        }
        if (prev < 0 || prev == off) break;
        off = prev;
    }
    return hp->root ? 0 : -1;
}

static int hp_ostm_cargar(HPDF *hp, uint32_t num) {
    if (num >= hp->xsize || hp->xref[num].tipo != 1) return -1;
    long long off = (long long)hp->xref[num].f1;
    if (off < 0 || off >= hp->tam) return -1;
    size_t cap = 8192;
    if ((long long)cap > hp->tam - off) cap = (size_t)(hp->tam - off);
    unsigned char *buf = (unsigned char *)malloc(cap + 1);
    if (!buf) return -1;
    if (hp_pread(hp, off, buf, cap) != 0) { free(buf); return -1; }
    HLex l = { buf, cap, 0, 0 };
    long long n1, g1;
    size_t pos = 0;
    if (hp_parse_num_tok(buf, cap, &pos, &n1) != 0 ||
        hp_parse_num_tok(buf, cap, &pos, &g1) != 0) { free(buf); return -1; }
    while (pos < cap && h_ws(buf[pos])) pos++;
    if (pos + 3 > cap || memcmp(buf + pos, "obj", 3)) { free(buf); return -1; }
    l.i = pos + 3;
    hl_skip(&l);
    HObj *dict = h_parse_dict(&l, 0);
    if (!dict || l.err) { h_libera(dict); free(buf); return -1; }
    long long n_obj = 0, first = 0, largo = 0;
    HObj *no = h_dict_get(dict, "N");
    HObj *fo = h_dict_get(dict, "First");
    HObj *lo = h_dict_get(dict, "Length");
    if (!no || !fo || !lo || h_a_int(no, &n_obj) || h_a_int(fo, &first) ||
        h_a_int(lo, &largo) || n_obj <= 0 || n_obj > 200000 ||
        first < 0 || largo < 0) {
        h_libera(dict); free(buf); return -1;
    }
    hl_skip(&l);
    if (l.i + 6 > l.n || memcmp(buf + l.i, "stream", 6)) {
        h_libera(dict); free(buf); return -1;
    }
    l.i += 6;
    if (l.i < l.n && buf[l.i] == '\r') l.i++;
    if (l.i < l.n && buf[l.i] == '\n') l.i++;
    long long data_abs = off + (long long)l.i;
    unsigned char *crudo = (unsigned char *)malloc((size_t)largo ? (size_t)largo : 1);
    if (!crudo) { h_libera(dict); free(buf); return -1; }
    if (largo && hp_pread(hp, data_abs, crudo, (size_t)largo) != 0) {
        free(crudo); h_libera(dict); free(buf); return -1;
    }
    VBuf dec = {0};
    int ok = -1;
    if (hp_filtro_flate(dict)) {
        if (h_inflate_zlib(crudo, (size_t)largo, &dec) == 0) ok = 0;
    } else {
        if (vb_add(&dec, crudo, (size_t)largo) == 0) ok = 0;
    }
    free(crudo);
    h_libera(dict);
    free(buf);
    if (ok != 0) { free(dec.p); return -1; }
    if ((size_t)first > dec.n) { free(dec.p); return -1; }
    /* cabecera de pares objnum offset */
    uint32_t *nums = (uint32_t *)malloc((size_t)n_obj * sizeof *nums);
    uint32_t *offs = (uint32_t *)malloc((size_t)n_obj * sizeof *offs);
    if (!nums || !offs) { free(nums); free(offs); free(dec.p); return -1; }
    HLex hl = { dec.p, (size_t)first, 0, 0 };
    for (long long i = 0; i < n_obj; i++) {
        long long a, b;
        if (hp_parse_num_tok(hl.p, hl.n, &hl.i, &a) != 0 ||
            hp_parse_num_tok(hl.p, hl.n, &hl.i, &b) != 0 ||
            a < 0 || b < 0 || (size_t)first + (size_t)b > dec.n) {
            free(nums); free(offs); free(dec.p); return -1;
        }
        nums[i] = (uint32_t)a;
        offs[i] = (uint32_t)b;
    }
    if (hp->n_stms == hp->cap_stms) {
        int nc = hp->cap_stms ? hp->cap_stms * 2 : 16;
        HOStm *q = (HOStm *)realloc(hp->stms, (size_t)nc * sizeof *q);
        if (!q) { free(nums); free(offs); free(dec.p); return -1; }
        hp->stms = q; hp->cap_stms = nc;
    }
    HOStm *st = &hp->stms[hp->n_stms];
    st->num = num;
    st->datos = dec.p;
    st->len = dec.n;
    st->first = (uint32_t)first;
    st->n = (uint32_t)n_obj;
    st->nums = nums;
    st->offs = offs;
    hp->stm_map[num] = hp->n_stms;
    hp->n_stms++;
    return 0;
}

/* Lee un objeto directo (tipo 1) en offset `off`. */
static HObj *hp_objeto_directo(HPDF *hp, long long off, long long esperado) {
    if (off < 0 || off >= hp->tam) return NULL;
    size_t cap = 16384;
    if ((long long)cap > hp->tam - off) cap = (size_t)(hp->tam - off);
    unsigned char *buf = (unsigned char *)malloc(cap + 1);
    if (!buf) return NULL;
    if (hp_pread(hp, off, buf, cap) != 0) { free(buf); return NULL; }
    size_t pos = 0;
    long long num, gen;
    if (hp_parse_num_tok(buf, cap, &pos, &num) != 0 ||
        hp_parse_num_tok(buf, cap, &pos, &gen) != 0) { free(buf); return NULL; }
    while (pos < cap && h_ws(buf[pos])) pos++;
    if (pos + 3 > cap || memcmp(buf + pos, "obj", 3)) { free(buf); return NULL; }
    if (esperado >= 0 && num != esperado) { free(buf); return NULL; }
    HLex l = { buf, cap, pos + 3, 0 };
    hl_skip(&l);
    HObj *o = h_parse_valor(&l, 0);
    if (!o || l.err) { h_libera(o); free(buf); return NULL; }
    if (o->type == OT_DICT) {
        HLex l2 = l;
        hl_skip(&l2);
        if (l2.i + 6 <= l2.n && !memcmp(buf + l2.i, "stream", 6)) {
            l2.i += 6;
            if (l2.i < l2.n && buf[l2.i] == '\r') l2.i++;
            if (l2.i < l2.n && buf[l2.i] == '\n') l2.i++;
            long long data_abs = off + (long long)l2.i;
            long long largo = 0;
            HObj *lo = h_dict_get(o, "Length");
            if (!lo) { h_libera(o); free(buf); return NULL; }
            if (lo->type == OT_REF) {
                HObj *lv = NULL;
                if (lo->ref_num >= 0 && lo->ref_num < (int)hp->xsize &&
                    hp->xref[lo->ref_num].tipo == 1) {
                    lv = hp_objeto_directo(hp, (long long)hp->xref[lo->ref_num].f1, lo->ref_num);
                }
                if (!lv || h_a_int(lv, &largo) != 0) { h_libera(lv); h_libera(o); free(buf); return NULL; }
                h_libera(lv);
            } else if (h_a_int(lo, &largo) != 0) { h_libera(o); free(buf); return NULL; }
            if (largo < 0 || data_abs + largo > hp->tam) { h_libera(o); free(buf); return NULL; }
            unsigned char *datos = (unsigned char *)malloc((size_t)largo ? (size_t)largo : 1);
            if (!datos) { h_libera(o); free(buf); return NULL; }
            if (largo && hp_pread(hp, data_abs, datos, (size_t)largo) != 0) {
                free(datos); h_libera(o); free(buf); return NULL;
            }
            HObj *s = h_nuevo(OT_STREAM);
            if (!s) { free(datos); h_libera(o); free(buf); return NULL; }
            s->dict = o;
            s->data = datos;
            s->datalen = (size_t)largo;
            free(buf);
            return s;
        }
    }
    free(buf);
    return o;
}

static HObj *hp_obtener(HPDF *hp, int num) {
    if (num < 0 || (uint32_t)num >= hp->xsize) return NULL;
    HXEnt *e = &hp->xref[num];
    if (e->tipo == 1) {
        return hp_objeto_directo(hp, (long long)e->f1, num);
    }
    if (e->tipo == 2) {
        uint32_t stm_num = (uint32_t)e->f1;
        uint32_t idx = e->f2;
        if (stm_num >= (uint32_t)hp->xsize) return NULL;
        if (hp->stm_map[stm_num] < 0) {
            if (hp_ostm_cargar(hp, stm_num) != 0) return NULL;
        }
        HOStm *st = &hp->stms[hp->stm_map[stm_num]];
        if (idx >= st->n) return NULL;
        size_t ini = (size_t)st->first + st->offs[idx];
        size_t fin = (idx + 1 < st->n) ? (size_t)st->first + st->offs[idx + 1] : st->len;
        if (ini > st->len || fin > st->len || fin < ini) return NULL;
        HLex l = { st->datos + ini, fin - ini, 0, 0 };
        HObj *o = h_parse_valor(&l, 0);
        if (!o || l.err) { h_libera(o); return NULL; }
        return o;
    }
    return NULL;
}

/* Resuelve una referencia o entero directo. */
static int hp_entero(HPDF *hp, HObj *o, long long *out, int prof) {
    if (!o) return -1;
    if (o->type == OT_REF) {
        if (prof > 8) return -1;
        HObj *v = hp_obtener(hp, o->ref_num);
        if (!v) return -1;
        int r = hp_entero(hp, v, out, prof + 1);
        h_libera(v);
        return r;
    }
    return h_a_int(o, out);
}

/* Resuelve nombre o diccionario/array referenciado (devuelve objeto nuevo). */
static HObj *hp_resolver(HPDF *hp, HObj *o, int prof) {
    if (!o) return NULL;
    if (o->type == OT_REF) {
        if (prof > 16) return NULL;
        HObj *v = hp_obtener(hp, o->ref_num);
        if (!v) return NULL;
        HObj *r = hp_resolver(hp, v, prof + 1);
        h_libera(v);
        return r;
    }
    return h_clonar(o);
}

/* ------------------------------------------------------------------ */
/* Trazado de paginas e herencia                                       */
/* ------------------------------------------------------------------ */
typedef struct {
    int indice;
    int orig_num;
    HObj *page; /* diccionario ya con herencia incorporada */
} HPagina;

typedef struct {
    HPDF *hp;
    HObj *inh[5];
    long long pasos;
    long long max_pasos;
} HRec;

static const char *H_HEREDADAS[5] = { "MediaBox", "CropBox", "Rotate", "UserUnit", "Resources" };

static void hrec_hereda(HRec *r, HObj *dict) {
    if (!dict || dict->type != OT_DICT) return;
    for (int k = 0; k < 5; k++) {
        HObj *v = h_dict_get(dict, H_HEREDADAS[k]);
        if (v) {
            /* el ancestro mas cercano sustituye al anterior */
            HObj *c = h_clonar(v);
            if (c) {
                h_libera(r->inh[k]);
                r->inh[k] = c;
            }
        }
    }
}

static void hrec_libera(HRec *r) {
    for (int k = 0; k < 5; k++) { h_libera(r->inh[k]); r->inh[k] = NULL; }
}

/* Localiza la pagina `objetivo` (1..N) desde la raiz. */
static HObj *h_buscar_pagina(HPDF *hp, HObj *raiz_ref, int objetivo, int *orig_num) {
    HRec r;
    memset(&r, 0, sizeof r);
    r.hp = hp;
    r.max_pasos = 2000000;
    int cur_num = raiz_ref->ref_num;
    long long target = objetivo;
    HObj *resultado = NULL;
    int prev_num = -1;
    for (;;) {
        if (++r.pasos > r.max_pasos) break;
        HObj *nodo = hp_obtener(hp, cur_num);
        if (!nodo || nodo->type != OT_DICT) { h_libera(nodo); break; }
        hrec_hereda(&r, nodo);
        HObj *tipo = h_dict_get(nodo, "Type");
        int es_page = 0, es_pages = 0;
        if (tipo && tipo->type == OT_NAME) {
            if (h_nombre_igual(tipo->raw, tipo->rawlen, "Page")) es_page = 1;
            else if (h_nombre_igual(tipo->raw, tipo->rawlen, "Pages")) es_pages = 1;
        }
        if (!es_page && !es_pages) {
            if (h_dict_get(nodo, "Kids")) es_pages = 1;
            else if (h_dict_get(nodo, "Contents") || h_dict_get(nodo, "MediaBox")) es_page = 1;
        }
        if (es_page) {
            if (target == 1) {
                HObj *pg = h_clonar(nodo);
                if (pg) {
                    h_dict_quitar(pg, "Parent");
                    for (int k = 0; k < 5; k++) {
                        if (r.inh[k] && !h_dict_get(pg, H_HEREDADAS[k])) {
                            HObj *v = h_clonar(r.inh[k]);
                            if (v) h_dict_set(pg, H_HEREDADAS[k], v);
                        }
                    }
                    *orig_num = cur_num;
                    resultado = pg;
                }
            }
            h_libera(nodo);
            break;
        }
        HObj *kids = h_dict_get(nodo, "Kids");
        HObj *kids_r = hp_resolver(hp, kids, 0);
        if (!kids_r || kids_r->type != OT_ARR) {
            h_libera(kids_r);
            h_libera(nodo);
            break;
        }
        long long cnt_nodo = 0;
        HObj *co = h_dict_get(nodo, "Count");
        if (hp_entero(hp, co, &cnt_nodo, 0) != 0) cnt_nodo = 0;
        int elegido = -1;
        for (size_t i = 0; i < kids_r->n; i++) {
            HObj *kid = kids_r->items[i];
            if (!kid || kid->type != OT_REF) continue;
            HObj *kn = hp_obtener(hp, kid->ref_num);
            if (!kn || kn->type != OT_DICT) { h_libera(kn); continue; }
            HObj *kt = h_dict_get(kn, "Type");
            int kpage = 0, kpages = 0;
            if (kt && kt->type == OT_NAME) {
                if (h_nombre_igual(kt->raw, kt->rawlen, "Page")) kpage = 1;
                else if (h_nombre_igual(kt->raw, kt->rawlen, "Pages")) kpages = 1;
            }
            if (!kpage && !kpages) {
                if (h_dict_get(kn, "Kids")) kpages = 1;
                else kpage = 1;
            }
            long long kcnt = 1;
            if (kpages) {
                HObj *kc = h_dict_get(kn, "Count");
                if (hp_entero(hp, kc, &kcnt, 0) != 0 || kcnt <= 0) kcnt = 0;
            }
            h_libera(kn);
            if (kcnt <= 0) continue;
            if (target > kcnt) {
                target -= kcnt;
            } else {
                /* no bajar por un Count que no decrece en un ciclo */
                if (kpages && cnt_nodo > 0 && kcnt > cnt_nodo) {
                    target = -1;
                    break;
                }
                if (kid->ref_num == cur_num || kid->ref_num == prev_num) {
                    target = -1;
                    break;
                }
                prev_num = cur_num;
                cur_num = kid->ref_num;
                elegido = 1;
                break;
            }
        }
        h_libera(kids_r);
        h_libera(nodo);
        if (target < 0 || elegido != 1) break;
    }
    hrec_libera(&r);
    return resultado;
}

/* ------------------------------------------------------------------ */
/* Copia del grafo de objetos alcanzable                               */
/* ------------------------------------------------------------------ */
typedef struct {
    int orig;
    int nuevo;
} HMap;

typedef struct {
    HPDF *hp;
    HObj **objs;
    size_t n, cap;
    HMap *map;
    size_t nmap, capmap;
    int error;
} HCop;

static int hcop_buscar(HCop *c, int orig) {
    for (size_t i = 0; i < c->nmap; i++)
        if (c->map[i].orig == orig) return c->map[i].nuevo;
    return 0;
}

static void hcop_anotar(HCop *c, int orig, int nuevo) {
    if (c->nmap == c->capmap) {
        size_t nc = c->capmap ? c->capmap * 2 : 64;
        HMap *q = (HMap *)realloc(c->map, nc * sizeof *q);
        if (!q) { c->error = 1; return; }
        c->map = q; c->capmap = nc;
    }
    c->map[c->nmap].orig = orig;
    c->map[c->nmap].nuevo = nuevo;
    c->nmap++;
}

static int hcop_nuevo_obj(HCop *c, HObj *o) {
    if (c->n == c->cap) {
        size_t nc = c->cap ? c->cap * 2 : 64;
        HObj **q = (HObj **)realloc(c->objs, nc * sizeof *q);
        if (!q) { c->error = 1; return 0; }
        c->objs = q; c->cap = nc;
    }
    c->objs[c->n] = o;
    c->n++;
    return (int)c->n; /* numero 1-indexado */
}

static HObj *hcop_valor(HCop *c, HObj *o);

static int hcop_ref(HCop *c, int orig_num) {
    int ya = hcop_buscar(c, orig_num);
    if (ya) return ya;
    if (c->n >= 8000) { c->error = 1; return 0; }
    HObj *orig = hp_obtener(c->hp, orig_num);
    if (!orig) { c->error = 1; return 0; }
    /* reservar numero antes de bajar (ciclos) */
    int nuevo = hcop_nuevo_obj(c, NULL);
    if (c->error) { h_libera(orig); return 0; }
    hcop_anotar(c, orig_num, nuevo);
    HObj *clon = hcop_valor(c, orig);
    h_libera(orig);
    if (!clon || c->error) { h_libera(clon); c->error = 1; return 0; }
    c->objs[nuevo - 1] = clon;
    return nuevo;
}

static HObj *hcop_valor(HCop *c, HObj *o) {
    if (!o) return NULL;
    if (o->type == OT_REF) {
        int nn = hcop_ref(c, o->ref_num);
        if (!nn) return NULL;
        HObj *r = h_nuevo(OT_REF);
        if (!r) { c->error = 1; return NULL; }
        r->ref_num = nn;
        r->ref_gen = 0;
        return r;
    }
    if (o->type == OT_STREAM) {
        HObj *s = h_nuevo(OT_STREAM);
        if (!s) { c->error = 1; return NULL; }
        s->dict = hcop_valor(c, o->dict);
        if (!s->dict) { h_libera(s); c->error = 1; return NULL; }
        s->data = (unsigned char *)malloc(o->datalen ? o->datalen : 1);
        if (!s->data) { h_libera(s); c->error = 1; return NULL; }
        if (o->datalen) memcpy(s->data, o->data, o->datalen);
        s->datalen = o->datalen;
        /* /Length directo y exacto */
        char tmp[32];
        int n = snprintf(tmp, sizeof tmp, "%zu", s->datalen);
        HObj *num = h_nuevo(OT_NUM);
        if (!num) { h_libera(s); c->error = 1; return NULL; }
        num->raw = h_dup((const unsigned char *)tmp, (size_t)n);
        num->rawlen = (size_t)n;
        if (!num->raw || h_dict_set(s->dict, "Length", num) != 0) {
            h_libera(num); h_libera(s); c->error = 1; return NULL;
        }
        return s;
    }
    if (o->type == OT_ARR) {
        HObj *a = h_nuevo(OT_ARR);
        if (!a) { c->error = 1; return NULL; }
        for (size_t i = 0; i < o->n; i++) {
            HObj *v = hcop_valor(c, o->items[i]);
            if (!v) { h_libera(a); c->error = 1; return NULL; }
            HObj **ni = (HObj **)realloc(a->items, (a->n + 1) * sizeof *ni);
            if (!ni) { h_libera(v); h_libera(a); c->error = 1; return NULL; }
            a->items = ni; a->items[a->n++] = v;
        }
        return a;
    }
    if (o->type == OT_DICT) {
        HObj *d = h_nuevo(OT_DICT);
        if (!d) { c->error = 1; return NULL; }
        for (size_t i = 0; i < o->n; i++) {
            HObj *v = hcop_valor(c, o->pairs[i].v);
            if (!v) { h_libera(d); c->error = 1; return NULL; }
            unsigned char *k = h_dup(o->pairs[i].k, o->pairs[i].klen);
            if (!k) { h_libera(v); h_libera(d); c->error = 1; return NULL; }
            HPar *np = (HPar *)realloc(d->pairs, (d->n + 1) * sizeof *np);
            if (!np) { free(k); h_libera(v); h_libera(d); c->error = 1; return NULL; }
            d->pairs = np;
            d->pairs[d->n].k = k;
            d->pairs[d->n].klen = o->pairs[i].klen;
            d->pairs[d->n].v = v;
            d->n++;
        }
        return d;
    }
    return h_clonar(o);
}

/* Copia el diccionario de una pagina (ya con herencia) y su grafo. */
static int hcop_pagina(HCop *c, HObj *page, int orig_num) {
    if (c->n >= 8000) return 0;
    int nuevo = hcop_nuevo_obj(c, NULL);
    if (c->error) return 0;
    hcop_anotar(c, orig_num, nuevo);
    HObj *d = h_nuevo(OT_DICT);
    if (!d) { c->error = 1; return 0; }
    for (size_t i = 0; i < page->n; i++) {
        if (h_nombre_igual(page->pairs[i].k, page->pairs[i].klen, "Parent")) continue;
        HObj *v = hcop_valor(c, page->pairs[i].v);
        if (!v) { h_libera(d); c->error = 1; return 0; }
        unsigned char *k = h_dup(page->pairs[i].k, page->pairs[i].klen);
        if (!k) { h_libera(v); h_libera(d); c->error = 1; return 0; }
        HPar *np = (HPar *)realloc(d->pairs, (d->n + 1) * sizeof *np);
        if (!np) { free(k); h_libera(v); h_libera(d); c->error = 1; return 0; }
        d->pairs = np;
        d->pairs[d->n].k = k;
        d->pairs[d->n].klen = page->pairs[i].klen;
        d->pairs[d->n].v = v;
        d->n++;
    }
    c->objs[nuevo - 1] = d;
    return nuevo;
}

/* ------------------------------------------------------------------ */
/* Serializacion del PDF virtual                                       */
/* ------------------------------------------------------------------ */
static int h_emitir(HObj *o, VBuf *b);

static int h_emitir_dict(HObj *d, VBuf *b) {
    if (vb_str(b, "<<") != 0) return -1;
    for (size_t i = 0; i < d->n; i++) {
        if (vb_ch(b, ' ') != 0) return -1;
        if (vb_add(b, d->pairs[i].k, d->pairs[i].klen) != 0) return -1;
        if (vb_ch(b, ' ') != 0) return -1;
        if (h_emitir(d->pairs[i].v, b) != 0) return -1;
    }
    return vb_str(b, ">>");
}

static int h_emitir(HObj *o, VBuf *b) {
    if (!o) return vb_str(b, "null");
    switch (o->type) {
    case OT_NULL: return vb_str(b, "null");
    case OT_BOOL: return vb_add(b, o->raw, o->rawlen);
    case OT_NUM: return vb_add(b, o->raw, o->rawlen);
    case OT_NAME: return vb_add(b, o->raw, o->rawlen);
    case OT_STR: return vb_add(b, o->raw, o->rawlen);
    case OT_REF: {
        char tmp[64];
        int n = snprintf(tmp, sizeof tmp, "%d 0 R", o->ref_num);
        return vb_add(b, tmp, (size_t)n);
    }
    case OT_ARR:
        if (vb_ch(b, '[') != 0) return -1;
        for (size_t i = 0; i < o->n; i++) {
            if (i && vb_ch(b, ' ') != 0) return -1;
            if (h_emitir(o->items[i], b) != 0) return -1;
        }
        return vb_ch(b, ']');
    case OT_DICT:
        return h_emitir_dict(o, b);
    case OT_STREAM:
        if (h_emitir_dict(o->dict, b) != 0) return -1;
        if (vb_str(b, "\nstream\n") != 0) return -1;
        if (vb_add(b, o->data, o->datalen) != 0) return -1;
        return vb_str(b, "\nendstream");
    default:
        return vb_str(b, "null");
    }
}

static HObj *h_nodo_pages(int count, int k1, int k2) {
    HObj *d = h_nuevo(OT_DICT);
    if (!d) return NULL;
    HObj *t = h_nuevo(OT_NAME);
    if (!t) { h_libera(d); return NULL; }
    t->raw = h_dup((const unsigned char *)"/Pages", 6);
    t->rawlen = 6;
    if (!t->raw || h_dict_set(d, "Type", t) != 0) { h_libera(t); h_libera(d); return NULL; }
    HObj *kids = h_nuevo(OT_ARR);
    if (!kids) { h_libera(d); return NULL; }
    if (k1 > 0) {
        HObj *r = h_nuevo(OT_REF);
        if (!r) { h_libera(kids); h_libera(d); return NULL; }
        r->ref_num = k1;
        HObj **ni = (HObj **)realloc(kids->items, sizeof *ni);
        if (!ni) { h_libera(r); h_libera(kids); h_libera(d); return NULL; }
        kids->items = ni; kids->items[kids->n++] = r;
    }
    if (k2 > 0) {
        HObj *r = h_nuevo(OT_REF);
        if (!r) { h_libera(kids); h_libera(d); return NULL; }
        r->ref_num = k2;
        HObj **ni = (HObj **)realloc(kids->items, (kids->n + 1) * sizeof *ni);
        if (!ni) { h_libera(r); h_libera(kids); h_libera(d); return NULL; }
        kids->items = ni; kids->items[kids->n++] = r;
    }
    if (h_dict_set(d, "Kids", kids) != 0) { h_libera(kids); h_libera(d); return NULL; }
    char tmp[32];
    int n = snprintf(tmp, sizeof tmp, "%d", count);
    HObj *num = h_nuevo(OT_NUM);
    if (!num) { h_libera(d); return NULL; }
    num->raw = h_dup((const unsigned char *)tmp, (size_t)n);
    num->rawlen = (size_t)n;
    if (!num->raw || h_dict_set(d, "Count", num) != 0) {
        h_libera(num); h_libera(d); return NULL;
    }
    return d;
}

typedef struct {
    HCop *cop;
    int *indices; /* indices de paginas pedidas (ordenados, unicos) */
    int *nums;    /* numero de objeto virtual de cada indice */
    int n;
    int error;
} HArbol;

/* Construye un nodo /Pages para el rango [lo,hi] con las paginas pedidas
 * indices[i0..i1).  Se usa una fanout acotada de 1000 hijos por nodo para
 * mantener el arbol poco profundo y que ningun /Count de hijo supere el
 * limite que maneja el parser BF, sin recorrer cadenas de paginas muy
 * profundas. */
#define H_FANOUT 1000

static int h_arbol_construir(HArbol *a, int lo, int hi, int i0, int i1) {
    if (i0 >= i1) {
        HObj *d = h_nodo_pages(hi - lo + 1, 0, 0);
        if (!d) { a->error = 1; return 0; }
        int nn = hcop_nuevo_obj(a->cop, d);
        if (a->cop->error) return 0;
        return nn;
    }
    long long largo = (long long)hi - lo + 1;
    if (largo <= H_FANOUT) {
        /* nodo hoja: paginas pedidas y huecos como nodos /Pages vacios */
        HObj *kids = h_nuevo(OT_ARR);
        if (!kids) { a->error = 1; return 0; }
        int cursor = lo;
        int k = i0;
        int ok = 1;
        while (k < i1 && ok) {
            int p = a->indices[k];
            if (p > cursor) {
                int cnt = p - cursor;
                HObj *dum = h_nodo_pages(cnt, 0, 0);
                if (!dum) { ok = 0; break; }
                int dn = hcop_nuevo_obj(a->cop, dum);
                if (a->cop->error) { ok = 0; break; }
                HObj *r = h_nuevo(OT_REF);
                if (!r) { ok = 0; break; }
                r->ref_num = dn;
                HObj **ni = (HObj **)realloc(kids->items, (kids->n + 1) * sizeof *ni);
                if (!ni) { h_libera(r); ok = 0; break; }
                kids->items = ni; kids->items[kids->n++] = r;
            }
            HObj *r = h_nuevo(OT_REF);
            if (!r) { ok = 0; break; }
            r->ref_num = a->nums[k];
            HObj **ni = (HObj **)realloc(kids->items, (kids->n + 1) * sizeof *ni);
            if (!ni) { h_libera(r); ok = 0; break; }
            kids->items = ni; kids->items[kids->n++] = r;
            cursor = p + 1;
            k++;
        }
        if (ok && cursor <= hi) {
            HObj *dum = h_nodo_pages(hi - cursor + 1, 0, 0);
            if (!dum) ok = 0;
            else {
                int dn = hcop_nuevo_obj(a->cop, dum);
                if (a->cop->error) ok = 0;
                else {
                    HObj *r = h_nuevo(OT_REF);
                    if (!r) ok = 0;
                    else {
                        r->ref_num = dn;
                        HObj **ni = (HObj **)realloc(kids->items, (kids->n + 1) * sizeof *ni);
                        if (!ni) { h_libera(r); ok = 0; }
                        else { kids->items = ni; kids->items[kids->n++] = r; }
                    }
                }
            }
        }
        if (!ok) { h_libera(kids); a->error = 1; return 0; }
        HObj *d = h_nodo_pages((int)largo, 0, 0);
        if (!d) { h_libera(kids); a->error = 1; return 0; }
        if (h_dict_set(d, "Kids", kids) != 0) {
            h_libera(kids); h_libera(d); a->error = 1; return 0;
        }
        int nn = hcop_nuevo_obj(a->cop, d);
        if (a->cop->error) return 0;
        return nn;
    }
    /* rango grande: repartir en hasta H_FANOUT hijos de igual tamano */
    long long chunk = (largo + H_FANOUT - 1) / H_FANOUT;
    HObj *kids = h_nuevo(OT_ARR);
    if (!kids) { a->error = 1; return 0; }
    int k = i0;
    int ok = 1;
    for (long long x = lo; x <= hi && ok; x += chunk) {
        long long fin = x + chunk - 1;
        if (fin > hi) fin = hi;
        int k2 = k;
        while (k2 < i1 && a->indices[k2] <= fin) k2++;
        int hijo = 0;
        if (k2 == k) {
            HObj *dum = h_nodo_pages((int)(fin - x + 1), 0, 0);
            if (!dum) { ok = 0; break; }
            hijo = hcop_nuevo_obj(a->cop, dum);
            if (a->cop->error) { ok = 0; break; }
        } else {
            hijo = h_arbol_construir(a, (int)x, (int)fin, k, k2);
            if (!hijo || a->error || a->cop->error) { ok = 0; break; }
        }
        HObj *r = h_nuevo(OT_REF);
        if (!r) { ok = 0; break; }
        r->ref_num = hijo;
        HObj **ni = (HObj **)realloc(kids->items, (kids->n + 1) * sizeof *ni);
        if (!ni) { h_libera(r); ok = 0; break; }
        kids->items = ni; kids->items[kids->n++] = r;
        k = k2;
    }
    if (!ok) { h_libera(kids); a->error = 1; return 0; }
    HObj *d = h_nodo_pages((int)largo, 0, 0);
    if (!d) { h_libera(kids); a->error = 1; return 0; }
    if (h_dict_set(d, "Kids", kids) != 0) {
        h_libera(kids); h_libera(d); a->error = 1; return 0;
    }
    int nn = hcop_nuevo_obj(a->cop, d);
    if (a->cop->error) return 0;
    return nn;
}

/* Compara indices para ordenar. */
static int h_cmp_int(const void *x, const void *y) {
    int a = *(const int *)x, b = *(const int *)y;
    return (a > b) - (a < b);
}

/*
 * Construye el PDF virtual con las paginas `pags` (1-indexadas).
 * Devuelve 0 y deja un buffer malloc en out y su tamano en out_len, o -1 si no aplica.
 */
static int pdf_virtual_paginas(int fd, long long tam, const int *pags, int npags,
                               unsigned char **out, size_t *out_len) {
    if (npags <= 0 || !pags || tam <= 0) return -1;
    HPDF hp;
    memset(&hp, 0, sizeof hp);
    hp.fd = fd;
    hp.tam = tam;
    hp.root = 0;
    int ret = -1;
    HObj *raiz = NULL;
    HCop cop;
    memset(&cop, 0, sizeof cop);
    cop.hp = &hp;
    HArbol arbol;
    memset(&arbol, 0, sizeof arbol);
    int *pedidas = NULL;
    int *orig = NULL;
    HObj **pages = NULL;
    int n_uniq = 0;
    VBuf pdf = {0};
    unsigned long *offs = NULL;

    if (hp_cargar_xref(&hp) != 0) goto fin;
    if (hp.stm_map == NULL) {
        hp.stm_map = (int *)malloc((size_t)hp.xsize * sizeof *hp.stm_map);
        if (!hp.stm_map) goto fin;
        for (uint32_t i = 0; i < hp.xsize; i++) hp.stm_map[i] = -1;
    }
    /* objeto catalogo -> /Pages */
    HObj *cat = hp_obtener(&hp, (int)hp.root);
    if (!cat || cat->type != OT_DICT) { h_libera(cat); goto fin; }
    HObj *pages_ref = h_dict_get(cat, "Pages");
    if (!pages_ref || pages_ref->type != OT_REF) { h_libera(cat); goto fin; }
    HObj *raiz_ref = h_nuevo(OT_REF);
    if (!raiz_ref) { h_libera(cat); goto fin; }
    raiz_ref->ref_num = pages_ref->ref_num;
    h_libera(cat);
    /* total de paginas */
    long long total = 0;
    HObj *raiz_obj = hp_obtener(&hp, raiz_ref->ref_num);
    if (!raiz_obj) { h_libera(raiz_ref); goto fin; }
    HObj *rt = h_dict_get(raiz_obj, "Type");
    int raiz_es_page = (rt && rt->type == OT_NAME &&
                        h_nombre_igual(rt->raw, rt->rawlen, "Page"));
    if (raiz_es_page) total = 1;
    else {
        HObj *co = h_dict_get(raiz_obj, "Count");
        if (hp_entero(&hp, co, &total, 0) != 0 || total <= 0) {
            h_libera(raiz_obj); h_libera(raiz_ref); goto fin;
        }
    }
    h_libera(raiz_obj);
    if (total > 100000000LL) { h_libera(raiz_ref); goto fin; }
    /* indices unicos ordenados */
    pedidas = (int *)malloc((size_t)npags * sizeof *pedidas);
    orig = (int *)malloc((size_t)npags * sizeof *orig);
    if (!pedidas || !orig) { h_libera(raiz_ref); goto fin; }
    for (int i = 0; i < npags; i++) {
        if (pags[i] < 1 || (long long)pags[i] > total) { h_libera(raiz_ref); goto fin; }
        pedidas[i] = pags[i];
    }
    qsort(pedidas, (size_t)npags, sizeof *pedidas, h_cmp_int);
    n_uniq = 0;
    for (int i = 0; i < npags; i++) {
        if (i == 0 || pedidas[i] != pedidas[i-1]) pedidas[n_uniq++] = pedidas[i];
    }
    /* buscar y copiar cada pagina */
    pages = (HObj **)calloc((size_t)n_uniq, sizeof *pages);
    arbol.indices = pedidas;
    arbol.nums = (int *)calloc((size_t)n_uniq, sizeof *arbol.nums);
    if (!pages || !arbol.nums) { h_libera(raiz_ref); goto fin; }
    for (int i = 0; i < n_uniq; i++) {
        int onum = 0;
        HObj *pg = h_buscar_pagina(&hp, raiz_ref, pedidas[i], &onum);
        if (!pg) { h_libera(raiz_ref); goto fin; }
        orig[i] = onum;
        pages[i] = pg;
    }
    h_libera(raiz_ref);
    raiz_ref = NULL;
    /* copiar paginas y grafo */
    for (int i = 0; i < n_uniq; i++) {
        int nn = hcop_pagina(&cop, pages[i], orig[i]);
        if (!nn || cop.error) goto fin;
        arbol.nums[i] = nn;
    }
    for (int i = 0; i < n_uniq; i++) { h_libera(pages[i]); pages[i] = NULL; }
    arbol.cop = &cop;
    int raiz_virtual = h_arbol_construir(&arbol, 1, (int)total, 0, n_uniq);
    if (!raiz_virtual || arbol.error || cop.error) goto fin;
    /* catalogo */
    HObj *catv = h_nuevo(OT_DICT);
    if (!catv) goto fin;
    HObj *tname = h_nuevo(OT_NAME);
    if (!tname) { h_libera(catv); goto fin; }
    tname->raw = h_dup((const unsigned char *)"/Catalog", 8);
    tname->rawlen = 8;
    if (!tname->raw || h_dict_set(catv, "Type", tname) != 0) {
        h_libera(tname); h_libera(catv); goto fin;
    }
    HObj *pref = h_nuevo(OT_REF);
    if (!pref) { h_libera(catv); goto fin; }
    pref->ref_num = raiz_virtual;
    if (h_dict_set(catv, "Pages", pref) != 0) {
        h_libera(pref); h_libera(catv); goto fin;
    }
    int cat_num = hcop_nuevo_obj(&cop, catv);
    if (cop.error) goto fin;
    if (cop.n >= 8000) goto fin;
    /* emitir */
    if (vb_str(&pdf, "%PDF-1.7\n%\xe2\xe3\xcf\xd3\n") != 0) goto fin;
    offs = (unsigned long *)calloc(cop.n + 1, sizeof *offs);
    if (!offs) goto fin;
    for (size_t i = 0; i < cop.n; i++) {
        if (!cop.objs[i]) goto fin;
        offs[i + 1] = (unsigned long)pdf.n;
        if (vb_fmt_u(&pdf, (unsigned long)(i + 1)) != 0) goto fin;
        if (vb_str(&pdf, " 0 obj\n") != 0) goto fin;
        if (h_emitir(cop.objs[i], &pdf) != 0) goto fin;
        if (vb_str(&pdf, "\nendobj\n") != 0) goto fin;
    }
    unsigned long xref_pos = (unsigned long)pdf.n;
    if (vb_str(&pdf, "xref\n0 ") != 0) goto fin;
    if (vb_fmt_u(&pdf, (unsigned long)(cop.n + 1)) != 0) goto fin;
    if (vb_str(&pdf, "\n0000000000 65535 f \n") != 0) goto fin;
    for (size_t i = 1; i <= cop.n; i++) {
        char tmp[32];
        int n = snprintf(tmp, sizeof tmp, "%010lu 00000 n \n", offs[i]);
        if (vb_add(&pdf, tmp, (size_t)n) != 0) goto fin;
    }
    if (vb_str(&pdf, "trailer\n<< /Size ") != 0) goto fin;
    if (vb_fmt_u(&pdf, (unsigned long)(cop.n + 1)) != 0) goto fin;
    if (vb_str(&pdf, " /Root ") != 0) goto fin;
    if (vb_fmt_u(&pdf, (unsigned long)cat_num) != 0) goto fin;
    if (vb_str(&pdf, " 0 R >>\nstartxref\n") != 0) goto fin;
    if (vb_fmt_u(&pdf, xref_pos) != 0) goto fin;
    if (vb_str(&pdf, "\n%%EOF\n") != 0) goto fin;
    *out = pdf.p;
    *out_len = pdf.n;
    pdf.p = NULL;
    ret = 0;

fin:
    free(pdf.p);
    free(offs);
    free(arbol.nums);
    free(pedidas);
    free(orig);
    if (pages) {
        for (int i = 0; i < n_uniq; i++) h_libera(pages[i]);
        free(pages);
    }
    for (size_t i = 0; i < cop.n; i++) h_libera(cop.objs[i]);
    free(cop.objs);
    free(cop.map);
    h_libera(raiz);
    for (int i = 0; i < hp.n_stms; i++) {
        free(hp.stms[i].datos);
        free(hp.stms[i].nums);
        free(hp.stms[i].offs);
    }
    free(hp.stms);
    free(hp.stm_map);
    free(hp.xref);
    return ret;
}
