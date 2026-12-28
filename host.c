/*
 * host.c: interfaz de línea de órdenes para el lector de PDF en Brainfuck.
 *
 * Hace de interfaz, entrada/salida, JSON y tiempos. El análisis (xref, árbol
 * de páginas, contenido, rasterizado) lo hace íntegramente el programa
 * Brainfuck (`lector`) en un proceso hijo por paso. El host no analiza ni
 * reescribe el PDF: se limita a pasar el fichero original.
 *
 * Uso:
 *   lector-fast FICHERO.pdf LADO_PX PREFIJO PAGINA [PAGINA...]
 *
 * Protocolo de salida, una línea JSON por paso:
 *
 *   {"paso":"motor","nombre":"Corchete","version":"0.21"}
 *
 *   {"paso":"abrir","s":T,"paginas":N}
 *     T = tiempo real de una pasada de apertura del lector Brainfuck en un
 *         proceso hijo nuevo: arranque, lectura del PDF, tabla xref, trailer,
 *         /Root, /Pages y /Count. Usa el modo consulta del lector y no dibuja
 *         ni escribe PPM. Es el tiempo hasta saber cuántas páginas tiene el
 *         documento.
 *     N = número de páginas que el lector devuelve en esa pasada
 *         ("BFPAG N\n"): el /Count del nodo raíz /Pages (o 1 si el nodo raíz
 *         es ya /Page). Si el PDF no tiene una xref clásica aprovechable o no
 *         se puede leer /Count, N = 0 (desconocido): nunca se inventa 1.
 *
 *   {"paso":"pagina","n":P,"s":T,"pt":[w,h],"px":[W,H]}
 *     T = tiempo real del proceso hijo que dibuja la página P: arranque,
 *         lectura y análisis del PDF, localización de la página, interpretación
 *         del contenido y rasterizado hasta cerrar stdout. El PPM que escupe
 *         el hijo se captura en memoria y se valida antes de parar el reloj;
 *         escribir el PPM final en disco queda fuera de T.
 *
 *   {"paso":"abrir"|"pagina",[n],"error":mensaje}
 *     Error del lector o de E/S. Si falla la apertura no se intentan páginas.
 *
 * Códigos de salida: 0 si todo fue bien; 1 si falló la apertura o alguna
 * página; 2 si los argumentos de línea de órdenes no son válidos.
 *
 * Entrada del lector por la vía clásica (PDFs de hasta CORCHETE_MAX_PDF):
 * cabecera "LADO PAGINA LEN\n" seguida del PDF original. Para PDFs mayores,
 * o cuando el lector acepta el protocolo interactivo, el host mantiene el
 * PDF abierto y sirve los rangos "BFRANG off len" con pread; tampoco en ese
 * caso analiza ni transforma el fichero.
 */
#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>

#define LADO_MAXIMO 1024
#include <unistd.h>

#define CABECERA_LEN 33 /* "%010d %010d %010lu\n": LADO PAGINA LEN */

static double ahora(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

/* Tarjetas de robustez del host: tiempo, memoria y tamaño de entrada/salida.
 * Se configuran por entorno para las pruebas (CORCHETE_TIMEOUT_MS,
 * CORCHETE_MEMORIA_MB, CORCHETE_MAX_SALIDA, CORCHETE_MAX_PDF). */
struct opciones {
    long timeout_ms;
    long memoria_mb;
    size_t max_salida;
    size_t max_pdf;
};

static long env_entero(const char *nombre, long defecto, long minimo, long maximo) {
    const char *v = getenv(nombre);
    if (!v || !*v) return defecto;
    errno = 0;
    char *fin = NULL;
    long n = strtol(v, &fin, 0);
    if (errno != 0 || fin == v || *fin != '\0') return defecto;
    if (n < minimo) n = minimo;
    if (maximo > 0 && n > maximo) n = maximo;
    return n;
}

/* Lee una bandera booleana de entorno: 1/0, y -1 si no está o no se reconoce. */
static int leer_bandera(const char *nombre) {
    const char *v = getenv(nombre);
    if (!v || !*v) return -1;
    if (strcmp(v, "1") == 0 || strcmp(v, "si") == 0 || strcmp(v, "sí") == 0 ||
        strcmp(v, "true") == 0 || strcmp(v, "TRUE") == 0 ||
        strcmp(v, "on") == 0 || strcmp(v, "ON") == 0 ||
        strcmp(v, "yes") == 0 || strcmp(v, "YES") == 0) return 1;
    if (strcmp(v, "0") == 0 || strcmp(v, "no") == 0 || strcmp(v, "NO") == 0 ||
        strcmp(v, "false") == 0 || strcmp(v, "FALSE") == 0 ||
        strcmp(v, "off") == 0 || strcmp(v, "OFF") == 0) return 0;
    return -1;
}

static struct opciones leer_opciones(void) {
    struct opciones op;
    op.timeout_ms = env_entero("CORCHETE_TIMEOUT_MS", 300000, 1, 3600000);
    op.memoria_mb = env_entero("CORCHETE_MEMORIA_MB", 3072, 16, 262144);
    long salida = env_entero("CORCHETE_MAX_SALIDA", 256L * 1024L * 1024L, 1024, 0);
    /* La vía clásica carga el PDF entero en una copia temporal. El lector BF
       tiene PDF_MAX = 3 730 000 bytes en su reparto de cinta: no se permite
       configurar un tope mayor. Los PDFs más grandes solo pueden ir por el
       modo rangos, que lee el original sin copiarlo. */
    long pdf = env_entero("CORCHETE_MAX_PDF", 3730000L, 1, 3730000L);
    op.max_salida = (size_t)salida;
    op.max_pdf = (size_t)pdf;
    return op;
}

static void limitar_hijo(const struct opciones *op) {
    struct rlimit rl;
    if (op->memoria_mb > 0) {
        rlim_t mem = (rlim_t)op->memoria_mb * 1024u * 1024u;
        rl.rlim_cur = mem;
        rl.rlim_max = mem;
        (void)setrlimit(RLIMIT_AS, &rl);
        (void)setrlimit(RLIMIT_DATA, &rl);
    }
    /* Tope de CPU algo mayor que el plazo: si el hijo ignora SIGTERM o
       se queda calculando, el núcleo también lo corta. */
    {
        long seg = op->timeout_ms / 1000 + 2;
        if (seg < 1) seg = 1;
        rl.rlim_cur = (rlim_t)seg;
        rl.rlim_max = (rlim_t)seg;
        (void)setrlimit(RLIMIT_CPU, &rl);
    }
    rl.rlim_cur = 0;
    rl.rlim_max = 0;
    (void)setrlimit(RLIMIT_CORE, &rl);
}

static void json_str(const char *s) {
    putchar('"');
    for (; s && *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') { putchar('\\'); putchar(c); }
        else if (c < 0x20) printf("\\u%04x", c);
        else putchar(c);
    }
    putchar('"');
}

static void evento_error(const char *paso, int n, const char *msg) {
    printf("{\"paso\":\"%s\"", paso);
    if (n > 0) printf(",\"n\":%d", n);
    printf(",\"error\":"); json_str(msg); printf("}\n");
    fflush(stdout);
}

static void evento_abrir(double s, int paginas) {
    printf("{\"paso\":\"abrir\",\"s\":%.6f,\"paginas\":%d}\n", s, paginas);
    fflush(stdout);
}

static void evento_pagina(int n, double s, int pw, int ph, int wpx, int hpx) {
    printf("{\"paso\":\"pagina\",\"n\":%d,\"s\":%.6f,\"pt\":[%d,%d],\"px\":[%d,%d]}\n",
           n, s, pw, ph, wpx, hpx);
    fflush(stdout);
}

static void describir_estado(int estado, char *buf, size_t n) {
    if (WIFEXITED(estado)) {
        snprintf(buf, n, "el lector en Brainfuck falló (código %d)", WEXITSTATUS(estado));
    } else if (WIFSIGNALED(estado)) {
        snprintf(buf, n, "el lector en Brainfuck murió con la señal %d", WTERMSIG(estado));
    } else {
        snprintf(buf, n, "el lector en Brainfuck terminó de forma anormal (estado %d)", estado);
    }
}

static char *ruta_lector(const char *argv0) {
    const char *base = argv0 ? strrchr(argv0, '/') : NULL;
    base = base ? base + 1 : (argv0 ? argv0 : "");
    const char *nombre = "lector_fast";
    const char *env = getenv("CORCHETE_LECTOR");
    if (!env || !*env) env = getenv("BF_LECTOR");
    if (env && *env) nombre = env;
    else if (strstr(base, "fast")) nombre = "lector_fast";
    else if (strcmp(base, "lector") == 0 || strstr(base, "normal")) nombre = "lector_bf";
    char *copia = strdup(argv0 ? argv0 : ".");
    if (!copia) return NULL;
    char *dir = dirname(copia);
    size_t n = strlen(dir) + strlen(nombre) + 2;
    char *ruta = malloc(n);
    if (ruta) snprintf(ruta, n, "%s/%s", dir, nombre);
    free(copia);
    return ruta;
}

static int parsear_entero(const char *s, long min, long max, int *out) {
    if (!s || !*s) return 0;
    errno = 0;
    char *fin = NULL;
    long v = strtol(s, &fin, 10);
    if (errno != 0 || fin == s || *fin != '\0' || v < min || v > max) return 0;
    *out = (int)v;
    return 1;
}

/* Buffer de bytes para capturar la salida del lector sin escribir el PPM aún. */
struct buffer {
    unsigned char *datos;
    size_t len;
    size_t cap;
    int sin_memoria;
};

static int buffer_anadir(struct buffer *b, const void *p, size_t n) {
    if (n == 0) return 0;
    if (b->sin_memoria) return -1;
    if (b->len + n < b->len) { b->sin_memoria = 1; return -1; }
    if (b->len + n > b->cap) {
        size_t cap = b->cap ? b->cap : 65536;
        while (cap < b->len + n) {
            if (cap > ((size_t)-1) / 2) { cap = b->len + n; break; }
            cap *= 2;
        }
        unsigned char *nuevo = realloc(b->datos, cap);
        if (!nuevo) { b->sin_memoria = 1; return -1; }
        b->datos = nuevo;
        b->cap = cap;
    }
    memcpy(b->datos + b->len, p, n);
    b->len += n;
    return 0;
}

/*
 * Crea un fichero temporal con la cabecera fija (33 bytes, se reescribe en
 * cada invocación con pwrite) seguida del PDF completo. Si el PDF supera
 * `max_pdf` bytes falla con EFBIG: no se trunca nunca. Devuelve un fd propio
 * (dup del tmpfile, que se cierra) o -1 con errno puesto; en *tam_out deja el
 * tamaño del PDF copiado.
 */
static int preparar_entrada(const char *fichero, size_t max_pdf, size_t *tam_out) {
    FILE *in = fopen(fichero, "rb");
    if (!in) return -1;
    FILE *tmp = tmpfile();
    if (!tmp) {
        int e = errno;
        fclose(in);
        errno = e;
        return -1;
    }
    static const char relleno[CABECERA_LEN + 1] = "0000000000 0000000000 0000000000\n";
    if (fwrite(relleno, 1, CABECERA_LEN, tmp) != CABECERA_LEN) goto error;
    unsigned char buf[65536];
    size_t copiado = 0;
    while (copiado < max_pdf) {
        size_t quiero = sizeof buf;
        if (quiero > max_pdf - copiado) quiero = max_pdf - copiado;
        size_t n = fread(buf, 1, quiero, in);
        if (n > 0) {
            if (fwrite(buf, 1, n, tmp) != n) goto error;
            copiado += n;
        } else {
            break;
        }
    }
    if (ferror(in)) goto error;
    if (copiado == max_pdf && fgetc(in) != EOF) {
        errno = EFBIG;
        goto error;
    }
    if (ferror(in)) goto error;
    if (fflush(tmp) != 0) goto error;
    fclose(in);
    int fd = dup(fileno(tmp));
    int e_dup = errno;
    fclose(tmp);
    if (fd < 0) { errno = e_dup; return -1; }
    if (tam_out) *tam_out = copiado;
    return fd;

error:;
    int e = errno ? errno : EIO;
    fclose(in);
    fclose(tmp);
    errno = e;
    return -1;
}

static int escribir_cabecera(int fd, int lado, int pagina, size_t tam) {
    char cab[CABECERA_LEN + 1];
    int n = snprintf(cab, sizeof cab, "%010d %010d %010lu\n", lado, pagina,
                     (unsigned long)tam);
    if (n != CABECERA_LEN) { errno = EINVAL; return -1; }
    ssize_t w = pwrite(fd, cab, (size_t)n, 0);
    if (w != n) {
        if (w >= 0) errno = EIO;
        return -1;
    }
    if (lseek(fd, 0, SEEK_SET) < 0) return -1;
    return 0;
}

/*
 * Lanza el lector con `fd_entrada` como stdin y captura todo su stdout en `out`.
 * Mide el tiempo real desde justo antes de fork hasta que el hijo termina y su
 * stdout se ha leído (sin contar la escritura posterior del PPM final).
 * Protecciones: el hijo comparte el grupo del host, con tope de memoria
 * (rlimit), tiempo límite y tope de bytes de salida; al excederlos se mata el
 * hijo y se devuelve -1 con `motivo`.  Devuelve 0 si terminó normalmente.
 */
static int ejecutar_lector(int fd_entrada, const char *lector, struct buffer *out,
                           double *segundos, int *estado, const struct opciones *op,
                           const char **motivo) {
    int fd[2];
    if (pipe(fd) != 0) return -1;
    double t = ahora();
    pid_t pid = fork();
    if (pid < 0) {
        int e = errno;
        close(fd[0]);
        close(fd[1]);
        errno = e;
        return -1;
    }
    if (pid == 0) {
        close(fd[0]);
        limitar_hijo(op);
        if (dup2(fd_entrada, 0) < 0) _exit(127);
        if (dup2(fd[1], 1) < 0) _exit(127);
        close(fd[1]);
        if (fd_entrada != 0 && fd_entrada != 1) close(fd_entrada);
        execl(lector, lector, (char *)NULL);
        fprintf(stderr, "brainfuck: no se pudo ejecutar %s: %s\n", lector, strerror(errno));
        _exit(127);
    }
    close(fd[1]);
    unsigned char buf[65536];
    int error_lectura = 0;
    int excedido = 0;
    int tiempo_agotado = 0;
    double limite = t + (double)op->timeout_ms / 1000.0;
    for (;;) {
        double restante = limite - ahora();
        if (restante <= 0) {
            tiempo_agotado = 1;
            break;
        }
        long ms = (long)(restante * 1000.0);
        if (ms < 1) ms = 1;
        if (ms > INT_MAX) ms = INT_MAX;
        struct pollfd pfd;
        pfd.fd = fd[0];
        pfd.events = POLLIN;
        pfd.revents = 0;
        int pr = poll(&pfd, 1, (int)ms);
        if (pr < 0) {
            if (errno == EINTR) continue;
            error_lectura = 1;
            break;
        }
        if (pr == 0) continue;
        ssize_t r = read(fd[0], buf, sizeof buf);
        if (r > 0) {
            if ((size_t)r > op->max_salida || out->len > op->max_salida - (size_t)r) {
                excedido = 1;
                break;
            }
            if (buffer_anadir(out, buf, (size_t)r) != 0) {
                error_lectura = 1;
                break;
            }
        } else if (r == 0) {
            break;
        } else if (errno != EINTR) {
            error_lectura = 1;
            break;
        }
    }
    int e_lectura = errno;
    close(fd[0]);
    int est = 0;
    if (!(excedido || tiempo_agotado)) {
        /* Aunque stdout ya haya dado EOF, el hijo puede seguir vivo (y
           colgado): se espera con el mismo plazo en vez de un waitpid
           bloqueante. */
        for (;;) {
            pid_t w = waitpid(pid, &est, WNOHANG);
            if (w == pid) break;
            if (w < 0) {
                if (errno == EINTR) continue;
                return -1;
            }
            double restante = limite - ahora();
            if (restante <= 0) {
                tiempo_agotado = 1;
                break;
            }
            long us = (long)(restante * 1000000.0);
            if (us > 10000) us = 10000;
            if (us < 1000) us = 1000;
            usleep((useconds_t)us);
        }
    }
    if (excedido || tiempo_agotado) {
        (void)kill(pid, SIGTERM);
        usleep(20000);
        (void)kill(pid, SIGKILL);
        while (waitpid(pid, &est, 0) < 0) {
            if (errno != EINTR) return -1;
        }
    }
    *segundos = ahora() - t;
    *estado = est;
    if (tiempo_agotado) {
        if (motivo) *motivo = "tiempo límite del lector excedido";
        errno = ETIMEDOUT;
        return -1;
    }
    if (excedido) {
        if (motivo) *motivo = "salida del lector excede el tope";
        errno = EFBIG;
        return -1;
    }
    if (error_lectura) {
        errno = out->sin_memoria ? ENOMEM : (e_lectura ? e_lectura : EIO);
        return -1;
    }
    return 0;
}

/* Separa la primera línea (hasta '\n') del resto de la salida capturada. */
static int separar_linea(const struct buffer *b, char *linea, size_t tam,
                         size_t *resto_off) {
    if (b->len == 0) return 0;
    const unsigned char *nl = memchr(b->datos, '\n', b->len);
    if (!nl) return 0;
    size_t k = (size_t)(nl - b->datos);
    if (k >= tam) k = tam - 1;
    memcpy(linea, b->datos, k);
    linea[k] = '\0';
    while (k > 0 && (linea[k - 1] == '\r' || linea[k - 1] == ' ' || linea[k - 1] == '\t')) {
        linea[--k] = '\0';
    }
    *resto_off = (size_t)(nl - b->datos) + 1;
    return 1;
}

static int parsear_bfpag(const char *linea, int *paginas) {
    if (strncmp(linea, "BFPAG ", 6) != 0) return 0;
    const char *s = linea + 6;
    while (*s == ' ') s++;
    if (!*s) return 0;
    errno = 0;
    char *fin = NULL;
    long v = strtol(s, &fin, 10);
    if (errno != 0 || fin == s || *fin != '\0' || v < 0 || v > INT_MAX) return 0;
    *paginas = (int)v;
    return 1;
}

static int parsear_bfpts(const char *linea, int *pw, int *ph, int *wpx, int *hpx) {
    char extra;
    int campos = sscanf(linea, "BFPTS %d %d %d %d %c", pw, ph, wpx, hpx, &extra);
    if (campos != 4) return 0;
    return *pw > 0 && *ph > 0 && *wpx > 0 && *hpx > 0;
}

static int es_espacio_ppm(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
}

/* Lee la cabecera PPM P6 del payload; devuelve 0 si no es un P6 válido. */
static int leer_cabecera_ppm(const unsigned char *d, size_t n, int *w, int *h,
                             size_t *datos_off) {
    size_t i = 0;
    const char *tokens[4];
    size_t longitudes[4];
    for (int t = 0; t < 4; t++) {
        while (i < n) {
            if (es_espacio_ppm(d[i])) { i++; continue; }
            if (d[i] == '#') {
                while (i < n && d[i] != '\n') i++;
                continue;
            }
            break;
        }
        if (i >= n) return 0;
        size_t ini = i;
        while (i < n && !es_espacio_ppm(d[i]) && d[i] != '#') i++;
        tokens[t] = (const char *)d + ini;
        longitudes[t] = i - ini;
    }
    if (longitudes[0] != 2 || tokens[0][0] != 'P' || tokens[0][1] != '6') return 0;
    char num[3][32];
    for (int t = 0; t < 3; t++) {
        if (longitudes[t + 1] == 0 || longitudes[t + 1] >= sizeof num[t]) return 0;
        memcpy(num[t], tokens[t + 1], longitudes[t + 1]);
        num[t][longitudes[t + 1]] = '\0';
        for (size_t k = 0; k < longitudes[t + 1]; k++) {
            if (num[t][k] < '0' || num[t][k] > '9') return 0;
        }
    }
    long vw = strtol(num[0], NULL, 10);
    long vh = strtol(num[1], NULL, 10);
    long vm = strtol(num[2], NULL, 10);
    if (vw <= 0 || vh <= 0 || vw > INT_MAX || vh > INT_MAX || vm != 255) return 0;
    if (i >= n || !es_espacio_ppm(d[i])) return 0;
    i++; /* un único carácter de espacio tras el máximo, como en la especificación */
    *w = (int)vw;
    *h = (int)vh;
    *datos_off = i;
    return 1;
}

static int escribir_ppm(const char *ruta, const unsigned char *datos, size_t n) {
    FILE *f = fopen(ruta, "wb");
    if (!f) return -1;
    int ok = fwrite(datos, 1, n, f) == n;
    int e = errno;
    if (fclose(f) != 0) { ok = 0; e = errno; }
    if (!ok) {
        unlink(ruta);
        errno = e ? e : EIO;
        return -1;
    }
    return 0;
}

/* ------------------------------------------------------------------------
 * Sesión BF persistente (protocolo v2, en lote)
 *
 * Entrada al lector (un solo proceso):
 *   "LADO NPAG P1 P2 ... PN\n" seguido del PDF hasta EOF.
 * Salida:
 *   "BFSES\n" (saludo de capacidad) y después, por cada página pedida,
 *   "BFPTS wpt hpt wpx hpx\n" + un PPM P6 completo.
 * El lector carga el PDF y la xref una vez, conserva la caché de Forms en
 * la cinta y atiende la cola de páginas sin relanzar el proceso.  Si el
 * lector no contesta "BFSES\n" (binario antiguo), el host mata al hijo y
 * recurre al protocolo de proceso por página de siempre.
 *
 * Las páginas se piden todas en la cabecera porque el lector BF consume el
 * PDF con `,` hasta EOF (stdin cerrado): no queda un canal de entrada vivo
 * para peticiones interactivas.  El host ya conoce todas las páginas de su
 * línea de órdenes, así que la cola reproduce el mismo orden y la caché
 * sobrevive entre ellas.
 * ---------------------------------------------------------------------- */

struct flujo {
    int fd;
    unsigned char buf[65536];
    size_t pos, len;
    int empujado;
    int error;
};

static int flujo_getc(struct flujo *f) {
    if (f->empujado >= 0) {
        int c = f->empujado;
        f->empujado = -1;
        return c;
    }
    if (f->pos >= f->len) {
        for (;;) {
            ssize_t r = read(f->fd, f->buf, sizeof f->buf);
            if (r > 0) { f->pos = 0; f->len = (size_t)r; break; }
            if (r == 0) return -1;
            if (errno != EINTR) { f->error = 1; return -1; }
        }
    }
    return f->buf[f->pos++];
}

static int flujo_linea(struct flujo *f, char *linea, size_t tam) {
    size_t n = 0;
    for (;;) {
        int c = flujo_getc(f);
        if (c < 0) {
            if (n == 0) return 0;
            break;
        }
        if (c == '\n') break;
        if (n + 1 < tam) linea[n++] = (char)c;
        else return -1;
    }
    while (n > 0 && (linea[n - 1] == '\r' || linea[n - 1] == ' ' || linea[n - 1] == '\t'))
        n--;
    linea[n] = '\0';
    return 1;
}

static int flujo_token(struct flujo *f, char *out, size_t tam) {
    for (;;) {
        int c = flujo_getc(f);
        if (c < 0) return 0;
        if (c == '#') {
            do { c = flujo_getc(f); } while (c >= 0 && c != '\n');
            if (c < 0) return 0;
            continue;
        }
        if (c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v')
            continue;
        size_t n = 0;
        while (c >= 0) {
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v') break;
            if (c == '#') { f->empujado = c; break; }
            if (n + 1 >= tam) return -1;
            out[n++] = (char)c;
            c = flujo_getc(f);
        }
        out[n] = '\0';
        return n > 0 ? 1 : 0;
    }
}

static int flujo_exacto(struct flujo *f, unsigned char *dst, size_t n) {
    for (size_t i = 0; i < n; i++) {
        int c = flujo_getc(f);
        if (c < 0) return -1;
        dst[i] = (unsigned char)c;
    }
    return 0;
}

/* Prepara un tmpfile con "0 LADO NPAG P1 ... PN\n" + PDF completo. Falla
 * con EFBIG si el PDF supera `max_pdf` bytes, sin truncarlo. Devuelve fd o -1. */
static int preparar_entrada_sesion(const char *fichero, int lado,
                                   const int *pags, int npag, size_t max_pdf) {
    FILE *in = fopen(fichero, "rb");
    if (!in) return -1;
    FILE *tmp = tmpfile();
    if (!tmp) {
        int e = errno;
        fclose(in);
        errno = e;
        return -1;
    }
    /* Prefijo "0 " (centinela): LADO nunca es 0; distingue la sesión de la
       cabecera clásica fija de 3 campos LADO PAGINA LEN. */
    if (fprintf(tmp, "0 %d %d", lado, npag) < 0) goto error;
    for (int i = 0; i < npag; i++) {
        if (fprintf(tmp, " %d", pags[i]) < 0) goto error;
    }
    if (fputc('\n', tmp) == EOF) goto error;
    unsigned char buf[65536];
    size_t copiado = 0;
    while (copiado < max_pdf) {
        size_t quiero = sizeof buf;
        if (quiero > max_pdf - copiado) quiero = max_pdf - copiado;
        size_t n = fread(buf, 1, quiero, in);
        if (n > 0) {
            if (fwrite(buf, 1, n, tmp) != n) goto error;
            copiado += n;
        } else break;
    }
    if (ferror(in)) goto error;
    if (copiado == max_pdf && fgetc(in) != EOF) {
        errno = EFBIG;
        goto error;
    }
    if (ferror(in)) goto error;
    if (fflush(tmp) != 0) goto error;
    fclose(in);
    int fd = dup(fileno(tmp));
    int e_dup = errno;
    fclose(tmp);
    if (fd < 0) { errno = e_dup; return -1; }
    if (lseek(fd, 0, SEEK_SET) < 0) {
        int e = errno;
        close(fd);
        errno = e;
        return -1;
    }
    return fd;

error:;
    int e = errno ? errno : EIO;
    fclose(in);
    fclose(tmp);
    errno = e;
    return -1;
}

static int es_ppm_entero(const char *s, long *v) {
    if (!s || !*s) return 0;
    for (const char *p = s; *p; p++) if (*p < '0' || *p > '9') return 0;
    errno = 0;
    long x = strtol(s, NULL, 10);
    if (errno != 0 || x < 0) return 0;
    *v = x;
    return 1;
}

/*
 * Ejecuta una sesión BF persistente con la cola `pags[0..npag-1]`.
 * Devuelve 1 si el lector contestó "BFSES\n" (sesión reconocida) y deja en
 * `*desde` el número de páginas ya procesadas (con evento JSON emitido, o
 * con error emitido para la primera fallida y saltada).  Devuelve 0 si el
 * lector no reconoció la sesión: el llamante debe usar el camino antiguo
 * para todas las páginas.
 */
static int sesion_paginas(const char *lector, int fd_entrada,
                          const int *pags, int npag, const char *prefijo,
                          int *fallos, int *desde, const struct opciones *op) {
    int fd[2];
    if (pipe(fd) != 0) return 0;
    double t_inicio = ahora();
    pid_t pid = fork();
    if (pid < 0) {
        int e = errno;
        close(fd[0]); close(fd[1]);
        errno = e;
        return 0;
    }
    if (pid == 0) {
        close(fd[0]);
        limitar_hijo(op);
        if (dup2(fd_entrada, 0) < 0) _exit(127);
        if (dup2(fd[1], 1) < 0) _exit(127);
        close(fd[1]);
        if (fd_entrada != 0 && fd_entrada != 1) close(fd_entrada);
        execl(lector, lector, (char *)NULL);
        fprintf(stderr, "brainfuck: no se pudo ejecutar %s: %s\n", lector, strerror(errno));
        _exit(127);
    }
    close(fd[1]);
    struct flujo f;
    memset(&f, 0, sizeof f);
    f.fd = fd[0];
    f.empujado = -1;

    char linea[256];
    int r;
    do { r = flujo_linea(&f, linea, sizeof linea); } while (r == 1 && linea[0] == '\0');
    if (r != 1 || strcmp(linea, "BFSES") != 0) {
        (void)kill(pid, SIGTERM);
        int est = 0;
        while (waitpid(pid, &est, 0) < 0 && errno == EINTR) {}
        close(fd[0]);
        return 0;
    }

    int i_pag = 0;
    double t_prev = t_inicio;
    int error_pagina = 0;
    char msg_error[160] = "salida de sesión inválida del lector";
    while (i_pag < npag) {
        do { r = flujo_linea(&f, linea, sizeof linea); }
        while (r == 1 && linea[0] == '\0');
        if (r != 1) {
            error_pagina = 1;
            snprintf(msg_error, sizeof msg_error, "el lector cerró la sesión antes de tiempo");
            break;
        }
        int pw = 0, ph = 0, wpx = 0, hpx = 0;
        if (!parsear_bfpts(linea, &pw, &ph, &wpx, &hpx)) {
            error_pagina = 1;
            snprintf(msg_error, sizeof msg_error, "el lector no devolvió metadatos");
            break;
        }
        char tok[4][64];
        long ww = 0, hh = 0, maxv = 0;
        int ppm_ok = 1;
        if (flujo_token(&f, tok[0], sizeof tok[0]) != 1 || strcmp(tok[0], "P6") != 0) ppm_ok = 0;
        if (ppm_ok && flujo_token(&f, tok[1], sizeof tok[1]) != 1) ppm_ok = 0;
        if (ppm_ok && flujo_token(&f, tok[2], sizeof tok[2]) != 1) ppm_ok = 0;
        if (ppm_ok && flujo_token(&f, tok[3], sizeof tok[3]) != 1) ppm_ok = 0;
        if (ppm_ok && (!es_ppm_entero(tok[1], &ww) || !es_ppm_entero(tok[2], &hh) ||
                       !es_ppm_entero(tok[3], &maxv))) ppm_ok = 0;
        if (ppm_ok && (maxv != 255 || ww != wpx || hh != hpx ||
                       ww <= 0 || hh <= 0 || ww > INT_MAX || hh > INT_MAX)) ppm_ok = 0;
        size_t nbytes = 0;
        unsigned char *datos = NULL;
        if (ppm_ok) {
            size_t ancho = (size_t)ww, alto = (size_t)hh;
            if (ancho > ((size_t)-1) / 3 / alto) ppm_ok = 0;
            else {
                nbytes = ancho * alto * 3;
                datos = malloc(nbytes ? nbytes : 1);
                if (!datos) ppm_ok = 0;
                else if (flujo_exacto(&f, datos, nbytes) != 0) ppm_ok = 0;
            }
        }
        if (!ppm_ok) {
            free(datos);
            error_pagina = 1;
            snprintf(msg_error, sizeof msg_error, "salida PPM del lector inválida");
            break;
        }
        double t_fin = ahora();
        double s = t_fin - t_prev;
        t_prev = t_fin;
        int p = pags[i_pag];
        char salida_ppm[4096];
        int nc = snprintf(salida_ppm, sizeof salida_ppm, "%s_p%d.ppm", prefijo, p);
        int ok_archivo = 0;
        if (nc > 0 && (size_t)nc < sizeof salida_ppm) {
            FILE *outf = fopen(salida_ppm, "wb");
            if (outf) {
                int okw = fprintf(outf, "P6\n%ld %ld\n255\n", ww, hh) > 0 &&
                          fwrite(datos, 1, nbytes, outf) == nbytes;
                int e = errno;
                if (fclose(outf) != 0) { okw = 0; e = errno; }
                if (!okw) { unlink(salida_ppm); errno = e ? e : EIO; }
                else ok_archivo = 1;
            }
        }
        free(datos);
        if (!ok_archivo) {
            evento_error("pagina", p, strerror(errno));
            (*fallos)++;
            i_pag++;
            error_pagina = 0; /* ya emitido; se sigue con las restantes en modo antiguo */
            break;
        }
        evento_pagina(p, s, pw, ph, wpx, hpx);
        i_pag++;
    }
    *desde = i_pag;
    close(fd[0]);
    /* Si quedan páginas sin atender, el hijo se termina y el llamante sigue
     * con el protocolo de proceso por página. */
    int est = 0;
    int terminado = 0;
    if (i_pag < npag) {
        kill(pid, SIGTERM);
        for (int k = 0; k < 30; k++) {
            pid_t w = waitpid(pid, &est, WNOHANG);
            if (w == pid) { terminado = 1; break; }
            if (w < 0 && errno != EINTR) break;
            struct timespec ts = {0, 100000000L};
            nanosleep(&ts, NULL);
        }
        if (!terminado) { kill(pid, SIGKILL); while (waitpid(pid, &est, 0) < 0 && errno == EINTR) {} }
    } else {
        while (waitpid(pid, &est, 0) < 0) {
            if (errno != EINTR) break;
        }
    }
    if (error_pagina && i_pag < npag) {
        int p = pags[i_pag];
        evento_error("pagina", p, msg_error);
        (*fallos)++;
        *desde = i_pag + 1;
    }
    if (i_pag >= npag && (!WIFEXITED(est) || WEXITSTATUS(est) != 0)) {
        /* El lector falló al final; las páginas ya emitidas son válidas. */
    }
    return 1;
}


/* ------------------------------------------------------------------------
 * Sesión BF interactiva con lectura por rangos (protocolo v3)
 *
 * El host NO reenvía el PDF: lo abre una vez y lo sirve a demanda con pread.
 * Activo por defecto; se desactiva con CORCHETE_RANGO=0 o CORCHETE_SESION=0.
 * Entrada al lector (pipes, sin EOF hasta FIN):
 *   "0 %d 0 %lld\n"   CENTINELA LADO 0 TAMANO_PDF   (NPAG = 0: modo rangos)
 * Salida del lector:
 *   "BFSES\n"                 saludo de capacidad
 *   "BFRANG off len\n"        petición de rango; el host responde 10 dígitos
 *                             ASCII con la longitud servida y esos bytes
 *                             (servida con pread; prefetch opcional con
 *                             F_RDADVISE/posix_fadvise, CORCHETE_PREFETCH=0
 *                             lo desactiva)
 *   "BFPAG N\n"               respuesta a "PAGINA 0" (consulta / apertura)
 *   "BFPTS wpt hpt wpx hpx\n" + PPM P6   respuesta a "PAGINA p"
 * El host envía, después de BFSES, "PAGINA 0\n" (abrir), luego una petición
 * "PAGINA p\n" por página esperando su PPM antes de mandar la siguiente
 * (latencia pura de página, sin solapamiento; ver «franjas» para las lentas) y por último "FIN\n".
 * Si el lector no contesta BFSES, muere o rompe el protocolo, el host lo
 * mata y recurre al camino anterior (consulta + sesión en lote o proceso por
 * página) para las páginas pendientes.
 * ---------------------------------------------------------------------- */

struct sesion_rango {
    pid_t pid;
    int fd_in;
    int fd_out;
    int fd_pdf;
    long long tam_pdf;
    double t_inicio;
    struct flujo f;
};

static int escribir_todo(int fd, const void *p, size_t n) {
    const unsigned char *q = (const unsigned char *)p;
    while (n > 0) {
        ssize_t w = write(fd, q, n);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (w == 0) { errno = EIO; return -1; }
        q += (size_t)w;
        n -= (size_t)w;
    }
    return 0;
}

static int flujo_espera(struct flujo *f, int ms) {
    if (f->pos < f->len || f->empujado >= 0) return 1;
    struct pollfd pfd;
    pfd.fd = f->fd;
    pfd.events = POLLIN;
    pfd.revents = 0;
    for (;;) {
        int r = poll(&pfd, 1, ms);
        if (r < 0 && errno == EINTR) continue;
        if (r < 0) return 0;
        return r > 0 ? 1 : 0;
    }
}

static int flujo_linea_ms(struct flujo *f, char *linea, size_t tam, int ms) {
    size_t n = 0;
    int primero = 1;
    for (;;) {
        if (primero) {
            if (!flujo_espera(f, ms)) return 0;
            primero = 0;
        }
        int c = flujo_getc(f);
        if (c < 0) {
            if (n == 0) return 0;
            break;
        }
        if (c == '\n') break;
        if (n + 1 < tam) linea[n++] = (char)c;
        else return -1;
    }
    while (n > 0 && (linea[n - 1] == '\r' || linea[n - 1] == ' ' || linea[n - 1] == '\t'))
        n--;
    linea[n] = '\0';
    return 1;
}

static void matar_y_esperar(pid_t pid) {
    if (pid <= 0) return;
    (void)kill(pid, SIGTERM);
    int est = 0;
    int terminado = 0;
    for (int k = 0; k < 10; k++) {
        pid_t w = waitpid(pid, &est, WNOHANG);
        if (w == pid || (w < 0 && errno != EINTR)) { terminado = 1; break; }
        struct timespec ts = {0, 20000000L};
        nanosleep(&ts, NULL);
    }
    if (!terminado) {
        (void)kill(pid, SIGKILL);
        while (waitpid(pid, &est, 0) < 0 && errno == EINTR) {}
    }
}

/* Prefetch opcional con posix_fadvise (CORCHETE_PREFETCH=0 lo desactiva).
 * El rango pedido se marca WILLNEED y se adelanta la siguiente ventana de
 * ~256 KiB: el lector pide los streams grandes por ventanas sucesivas y el
 * núcleo ya las tiene en caché de página cuando llega el siguiente BFRANG. */
static int prefetch_activo(void) {
    static int valor = -1;
    if (valor < 0) {
        const char *e = getenv("CORCHETE_PREFETCH");
        valor = !(e && strcmp(e, "0") == 0);
    }
    return valor;
}

static void sugerir_lectura(int fd_pdf, long long off, long long len) {
    if (off < 0 || len <= 0) return;
#if defined(__APPLE__)
    struct radvisory ra;
    ra.ra_offset = (off_t)off;
    ra.ra_count = (int)(len > INT_MAX ? INT_MAX : len);
    (void)fcntl(fd_pdf, F_RDADVISE, &ra);
#elif defined(__linux__)
    (void)posix_fadvise(fd_pdf, (off_t)off, (off_t)len,
                        POSIX_FADV_WILLNEED);
#else
    (void)fd_pdf; (void)off; (void)len;
#endif
}

/* octetos del PDF servidos al lector */
static long long rango_servido;

static void prefetch_rango(int fd_pdf, long long tam_pdf, long long off,
                           long long actual) {
    if (!prefetch_activo() || off < 0 || off >= tam_pdf) return;
    if (actual > 0) sugerir_lectura(fd_pdf, off, actual);
    long long sig = off + actual;
    if (sig < tam_pdf) {
        long long ventana = 256LL * 1024LL;
        long long queda = tam_pdf - sig;
        if (queda > ventana) queda = ventana;
        if (queda > 0) sugerir_lectura(fd_pdf, sig, queda);
    }
}

/* Sirve una línea "BFRANG off len" del hijo con pread del PDF. Devuelve 1 si
 * la línea era una petición y se sirvió bien, -1 si era inválida o falló la
 * lectura del original, 0 si la línea no era una petición. Nunca inventa
 * ceros ante un error o un EOF prematuro. Soporta streams mayores que la
 * ventana (262 144 B): el lector encadena peticiones por ventanas y este
 * bucle sirve cualquier len hasta 64 MiB en trozos de 64 KiB. */
static int servir_rango(int fd_in, int fd_pdf, long long tam_pdf,
                        const char *linea) {
    if (strncmp(linea, "BFRANG ", 7) != 0) return 0;
    long long off = -1, len = -1;
    char extra;
    char tok[64], rev[64];
    int campos = sscanf(linea + 7, "%63s %lld %c", tok, &len, &extra);
    if (campos == 2) {
        size_t nt = strlen(tok);
        if (nt > 0 && nt < sizeof rev) {
            for (size_t i = 0; i < nt; i++) rev[i] = tok[nt - 1 - i];
            rev[nt] = '\0';
            char *fin = NULL;
            errno = 0;
            long long v = strtoll(rev, &fin, 10);
            if (errno == 0 && fin && *fin == '\0' && v >= 0) off = v;
        }
    }
    if (campos != 2 || off < 0 || len < 0) return -1;
    if (len > (64LL << 20)) len = 64LL << 20;
    long long actual = 0;
    if (off < tam_pdf) {
        actual = len;
        if (actual > tam_pdf - off) actual = tam_pdf - off;
    }
    rango_servido += actual;
    prefetch_rango(fd_pdf, tam_pdf, off, actual);
    char cab[16];
    snprintf(cab, sizeof cab, "%010lld", actual);
    if (escribir_todo(fd_in, cab, 10) != 0) return -1;
    unsigned char buf[65536];
    long long queda = actual;
    off_t pos = (off_t)off;
    while (queda > 0) {
        size_t n = queda > (long long)sizeof buf ? sizeof buf : (size_t)queda;
        ssize_t r = pread(fd_pdf, buf, n, pos);
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) return -1;
        if (escribir_todo(fd_in, buf, (size_t)r) != 0) return -1;
        pos += r;
        queda -= r;
    }
    return 1;
}

static void cerrar_sesion_rango(struct sesion_rango *s, int enviar_fin) {
    if (s->fd_in >= 0) {
        if (enviar_fin) {
            const char *fin = "FIN\n";
            (void)escribir_todo(s->fd_in, fin, 4);
        }
        close(s->fd_in);
        s->fd_in = -1;
    }
    if (s->fd_out >= 0) {
        close(s->fd_out);
        s->fd_out = -1;
    }
    if (s->pid > 0) {
        int est = 0;
        int terminado = 0;
        for (int k = 0; k < 10; k++) {
            pid_t w = waitpid(s->pid, &est, WNOHANG);
            if (w == s->pid || (w < 0 && errno != EINTR)) { terminado = 1; break; }
            struct timespec ts = {0, 20000000L};
            nanosleep(&ts, NULL);
        }
        if (!terminado) matar_y_esperar(s->pid);
        s->pid = -1;
    }
}

/* Lanza el proceso lector en modo interactivo de rangos. Devuelve 1 si
 * contestó "BFSES\n" a tiempo; 0 si es un lector antiguo o falló el arranque
 * (en ese caso ya dejó el hijo muerto y los pipes cerrados). */
static int sesion_rango_abrir(struct sesion_rango *s, const char *lector,
                              int fd_pdf, long long tam_pdf, int lado,
                              const struct opciones *op) {
    memset(s, 0, sizeof *s);
    s->pid = -1;
    s->fd_in = -1;
    s->fd_out = -1;
    s->fd_pdf = fd_pdf;
    s->tam_pdf = tam_pdf;
    s->f.fd = -1;
    s->f.empujado = -1;
    int p_in[2], p_out[2];
    if (pipe(p_in) != 0) return 0;
    if (pipe(p_out) != 0) {
        close(p_in[0]); close(p_in[1]);
        return 0;
    }
    pid_t pid = fork();
    if (pid < 0) {
        close(p_in[0]); close(p_in[1]);
        close(p_out[0]); close(p_out[1]);
        return 0;
    }
    if (pid == 0) {
        close(p_in[1]);
        close(p_out[0]);
        limitar_hijo(op);
        if (dup2(p_in[0], 0) < 0) _exit(127);
        if (dup2(p_out[1], 1) < 0) _exit(127);
        close(p_in[0]);
        close(p_out[1]);
        execl(lector, lector, (char *)NULL);
        fprintf(stderr, "brainfuck: no se pudo ejecutar %s: %s\n", lector, strerror(errno));
        _exit(127);
    }
    s->t_inicio = ahora();
    close(p_in[0]);
    close(p_out[1]);
    s->pid = pid;
    s->fd_in = p_in[1];
    s->fd_out = p_out[0];
    s->f.fd = s->fd_out;
    char cab[64];
    int nc = snprintf(cab, sizeof cab, "0 %d 0 %lld\n", lado, tam_pdf);
    if (nc <= 0 || (size_t)nc >= sizeof cab ||
        escribir_todo(s->fd_in, cab, (size_t)nc) != 0) {
        cerrar_sesion_rango(s, 0);
        return 0;
    }
    char linea[256];
    int espera_ms = 2000;
    if (op && op->timeout_ms < espera_ms) espera_ms = (int)op->timeout_ms;
    int r = flujo_linea_ms(&s->f, linea, sizeof linea, espera_ms);
    if (r != 1 || strcmp(linea, "BFSES") != 0) {
        cerrar_sesion_rango(s, 0);
        return 0;
    }
    return 1;
}

static int rango_siguiente_linea(struct sesion_rango *s, char *linea,
                                 size_t tam) {
    for (;;) {
        int r = flujo_linea(&s->f, linea, tam);
        if (r != 1) return r;
        if (linea[0] == '\0') continue;
        int sr = servir_rango(s->fd_in, s->fd_pdf, s->tam_pdf, linea);
        if (sr > 0) continue;
        if (sr < 0) return -1;
        return 1;
    }
}

static int sesion_rango_contar(struct sesion_rango *s, int *paginas,
                               double *segundos) {
    static const char cmd[] = "PAGINA 0\n";
    double t = s->t_inicio;
    if (escribir_todo(s->fd_in, cmd, sizeof cmd - 1) != 0) return 0;
    char linea[256];
    int r = rango_siguiente_linea(s, linea, sizeof linea);
    if (r != 1 || !parsear_bfpag(linea, paginas)) return 0;
    *segundos = ahora() - t;
    return 1;
}

/* Una página dibujada: medidas en puntos y en píxeles, y sus píxeles. */
struct pagina_ppm {
    int pw, ph, wpx, hpx;
    size_t nbytes;
    unsigned char *datos;
};

/* Lee la respuesta a "PAGINA": la línea BFPTS y el PPM.  Devuelve NULL si está
 * bien o el motivo del fallo.  `linea` es la primera, ya leída. */
static const char *leer_pagina(struct sesion_rango *s, const char *linea,
                               struct pagina_ppm *pag) {
    memset(pag, 0, sizeof *pag);
    if (!parsear_bfpts(linea, &pag->pw, &pag->ph, &pag->wpx, &pag->hpx))
        return "el lector no devolvió metadatos";
    static const char mal[] = "salida PPM del lector inválida";
    char tok[4][64];
    long ww = 0, hh = 0, maxv = 0;
    for (int k = 0; k < 4; k++)
        if (flujo_token(&s->f, tok[k], sizeof tok[k]) != 1) return mal;
    if (strcmp(tok[0], "P6") != 0 || !es_ppm_entero(tok[1], &ww) ||
        !es_ppm_entero(tok[2], &hh) || !es_ppm_entero(tok[3], &maxv)) return mal;
    if (maxv != 255 || ww != pag->wpx || hh != pag->hpx || ww <= 0 || hh <= 0 ||
        ww > INT_MAX || hh > INT_MAX) return mal;
    size_t ancho = (size_t)ww, alto = (size_t)hh;
    if (ancho > ((size_t)-1) / 3 / alto) return mal;
    pag->nbytes = ancho * alto * 3;
    pag->datos = malloc(pag->nbytes);
    if (!pag->datos) return mal;
    if (flujo_exacto(&s->f, pag->datos, pag->nbytes) != 0) {
        free(pag->datos);
        pag->datos = NULL;
        return mal;
    }
    return NULL;
}

/* ----------------------------------------------------------------------
 * Franjas: una página que tarda se reparte entre los núcleos.
 *
 * Pasado CORCHETE_FRANJAS_MS se lanzan más procesos del mismo lector, cada uno
 * con la orden "PAGINA n k t": dibuja la misma página, pero solo hace falta la
 * franja de filas k de t.  El primero sigue con la página entera, por si acaba
 * antes.  CORCHETE_FRANJAS es cuántas (0 o 1: ninguna).
 * ---------------------------------------------------------------------- */
#define FRANJAS_MAX 64
/* Cada ayudante repite lo que el primero lleva leído, así que solo compensa si
 * ya no lee: tiene que llevar callado esta parte del tiempo de la página. */
#define REPARTO_CALLADO 0.25
/* Y si después de repartir lee más que esto, se deshace el reparto. */
#define REPARTO_LEE_MAX (8LL * 262144)

struct cruce {                  /* memoria común con los ayudantes */
    int medidas[FRANJAS_MAX][4];
    volatile int hecha[FRANJAS_MAX];
    unsigned char datos[(LADO_MAXIMO + 64) * (LADO_MAXIMO + 64) * 3];
};

struct reparto {
    int n;                      /* franjas; 0 = sin repartir */
    int quedan;
    pid_t pid[FRANJAS_MAX];
    struct cruce *c;
};

static int franjas_pedidas(void) {
    long cpu = sysconf(_SC_NPROCESSORS_ONLN);
    if (cpu > 16) cpu = 16;
    if (cpu < 1) cpu = 1;
    return (int)env_entero("CORCHETE_FRANJAS", cpu, 0, FRANJAS_MAX);
}

/* Si al anfitrión lo matan, sus ayudantes no se quedan dibujando. */
static volatile pid_t ayudante_padre, ayudante_lector;

static void ayudante_late(int sig) {
    (void)sig;
    if (getppid() == ayudante_padre) return;
    if (ayudante_lector > 0) (void)kill(ayudante_lector, SIGKILL);
    _exit(1);
}

/* Lo que hace cada ayudante; no vuelve. */
static void ayudante(const char *lector, const char *fichero, int lado,
                     const struct opciones *op, int p, int k, int n,
                     struct cruce *c) {
    struct sesion_rango s;
    struct stat st;
    struct pagina_ppm pag;
    char orden[96], linea[256];
    int fd = open(fichero, O_RDONLY);
    if (fd < 0 || fstat(fd, &st) != 0) _exit(1);
    if (!sesion_rango_abrir(&s, lector, fd, (long long)st.st_size, lado, op)) _exit(1);
    ayudante_lector = s.pid;
    struct sigaction sa = {0};
    sa.sa_handler = ayudante_late;
    sa.sa_flags = SA_RESTART;
    (void)sigaction(SIGALRM, &sa, NULL);
    struct itimerval cada = {{0, 250000}, {0, 250000}};
    (void)setitimer(ITIMER_REAL, &cada, NULL);
    int nc = snprintf(orden, sizeof orden, "PAGINA %d %d %d\n", p, k, n);
    int mal = escribir_todo(s.fd_in, orden, (size_t)nc) != 0 ||
              rango_siguiente_linea(&s, linea, sizeof linea) != 1 ||
              leer_pagina(&s, linea, &pag) != NULL ||
              pag.nbytes > sizeof c->datos;
    if (!mal) {
        size_t fila = (size_t)pag.wpx * 3;
        size_t y0 = (size_t)pag.hpx * (size_t)k / (size_t)n;
        size_t y1 = (size_t)pag.hpx * (size_t)(k + 1) / (size_t)n;
        memcpy(c->datos + y0 * fila, pag.datos + y0 * fila, (y1 - y0) * fila);
        c->medidas[k][0] = pag.pw;
        c->medidas[k][1] = pag.ph;
        c->medidas[k][2] = pag.wpx;
        c->medidas[k][3] = pag.hpx;
        __sync_synchronize();
        c->hecha[k] = 1;
    }
    (void)kill(s.pid, SIGKILL);
    _exit(mal);
}

/* Fuera lo que quede en marcha. */
static void reparto_acaba(struct reparto *r) {
    for (int k = 0; k < r->n; k++)
        if (r->pid[k] > 0) {
            (void)kill(-r->pid[k], SIGKILL);
            while (waitpid(r->pid[k], NULL, 0) < 0 && errno == EINTR) {}
            r->pid[k] = 0;
        }
    if (r->c) munmap(r->c, sizeof *r->c);
    r->c = NULL;
    r->n = 0;
}

static void reparto_empieza(struct reparto *r, const char *lector,
                            const char *fichero, int lado,
                            const struct opciones *op, int p, int n) {
    r->c = mmap(NULL, sizeof *r->c, PROT_READ | PROT_WRITE,
                MAP_SHARED | MAP_ANON, -1, 0);
    if (r->c == MAP_FAILED) { r->c = NULL; return; }
    r->n = r->quedan = n;
    for (int k = 0; k < n; k++) r->pid[k] = 0;
    ayudante_padre = getpid();
    for (int k = 0; k < n; k++) {
        pid_t pid = fork();
        if (pid == 0) {
            (void)setpgid(0, 0);        /* con su lector: se paran juntos */
            signal(SIGTERM, SIG_DFL);
            /* sin estorbar al primero, que puede acabar antes */
            (void)setpriority(PRIO_PROCESS, 0,
                              (int)env_entero("CORCHETE_FRANJAS_NICE", 10, 0, 19));
            ayudante(lector, fichero, lado, op, p, k, n, r->c);
        }
        if (pid < 0) { reparto_acaba(r); return; }
        (void)setpgid(pid, pid);
        r->pid[k] = pid;
    }
}

/* 1 si ya están todas y valen; si alguna falla se deja solo al primero. */
static int reparto_mira(struct reparto *r, struct pagina_ppm *pag) {
    for (int k = 0; k < r->n; k++) {
        int est = 0;
        if (r->pid[k] <= 0 || waitpid(r->pid[k], &est, WNOHANG) != r->pid[k]) continue;
        r->pid[k] = 0;
        r->quedan--;
        if (!r->c->hecha[k]) {
            reparto_acaba(r);
            return 0;
        }
    }
    if (r->n == 0 || r->quedan > 0) return 0;
    const int *m = r->c->medidas[0];
    pag->pw = m[0]; pag->ph = m[1]; pag->wpx = m[2]; pag->hpx = m[3];
    pag->nbytes = (size_t)m[2] * (size_t)m[3] * 3;
    pag->datos = malloc(pag->nbytes);
    int bien = pag->datos != NULL;
    if (bien) memcpy(pag->datos, r->c->datos, pag->nbytes);
    reparto_acaba(r);
    return bien;
}

/* La sesión se para a mitad de una página si las franjas acaban antes; para la
 * siguiente se abre otra. */
struct lectura {
    const char *lector, *fichero;
    int lado;
    const struct opciones *op;
};

/* Pide una página por el pipe y escribe su PPM. Devuelve 1 si bien, 2 si
 * error local de escritura (la sesión sigue viva) o 0 si la sesión murió o
 * devolvió algo inválido (el llamante debe matarla y seguir en fallback). */
static int sesion_rango_pagina(struct sesion_rango *s, int p,
                               const char *prefijo, const struct lectura *l) {
    char cmd[64];
    double t = ahora();
    if (s->pid <= 0 && !sesion_rango_abrir(s, l->lector, s->fd_pdf, s->tam_pdf,
                                           l->lado, l->op)) {
        evento_error("pagina", p, "no se pudo abrir otra sesión");
        return 0;
    }
    int nc = snprintf(cmd, sizeof cmd, "PAGINA %d\n", p);
    if (nc <= 0 || (size_t)nc >= sizeof cmd) return 0;
    if (escribir_todo(s->fd_in, cmd, (size_t)nc) != 0) {
        evento_error("pagina", p, "no se pudo pedir la página a la sesión");
        return 0;
    }
    struct pagina_ppm pag = {0};
    struct reparto rep = {0};
    int franjas = franjas_pedidas(), por_franjas = 0;
    double espera = (double)env_entero("CORCHETE_FRANJAS_MS", 1000, 0, 3600000) / 1000;
    double plazo = t + espera;
    double leido = t;           /* la última vez que pidió un rango */
    long long marca = 0;        /* lo servido al repartir */
    const char *motivo = NULL;
    char linea[256];
    for (;;) {
        if (franjas > 1 && !rep.n && ahora() >= plazo) {
            double callado = t + (leido - t) / (1 - REPARTO_CALLADO);
            if (callado > plazo) plazo = callado;
        }
        if (franjas > 1 && !rep.n && ahora() >= plazo) {
            reparto_empieza(&rep, l->lector, l->fichero, l->lado, l->op, p, franjas);
            marca = rango_servido;
            if (!rep.n) franjas = 0;
        }
        if (rep.n && rango_servido - marca > REPARTO_LEE_MAX) {
            reparto_acaba(&rep);
            memset(&rep, 0, sizeof rep);
            plazo = ahora() + espera;
        }
        if (rep.n) {
            if (reparto_mira(&rep, &pag)) { por_franjas = 1; break; }
            if (!rep.n) franjas = 0;    /* alguna falló: no se insiste */
        }
        if (franjas > 1 || rep.n) {
            int ms = 2;
            if (!rep.n) {
                ms = (int)((plazo - ahora()) * 1000) + 1;
                if (ms < 1) ms = 1;
            }
            if (!flujo_espera(&s->f, ms)) continue;
        }
        int r = flujo_linea(&s->f, linea, sizeof linea);
        if (r == 1 && linea[0] == '\0') continue;
        int sr = r == 1 ? servir_rango(s->fd_in, s->fd_pdf, s->tam_pdf, linea) : -1;
        if (sr > 0) { leido = ahora(); continue; }
        if (sr < 0) motivo = "el lector cerró la sesión antes de tiempo";
        else motivo = leer_pagina(s, linea, &pag);
        /* si el primero falla pueden valer las franjas */
        if (motivo && rep.n) {
            while (rep.n && !por_franjas) {
                struct timespec ts = {0, 2000000L};
                nanosleep(&ts, NULL);
                por_franjas = reparto_mira(&rep, &pag);
            }
            if (por_franjas) motivo = NULL;
        }
        break;
    }
    reparto_acaba(&rep);
    if (motivo) {
        evento_error("pagina", p, motivo);
        return 0;
    }
    double s_pag = ahora() - t;
    if (por_franjas) {
        int fd = s->fd_pdf;
        long long tam = s->tam_pdf;
        (void)kill(s->pid, SIGKILL);
        cerrar_sesion_rango(s, 0);
        s->fd_pdf = fd;
        s->tam_pdf = tam;
    }
    char salida_ppm[4096];
    int ncp = snprintf(salida_ppm, sizeof salida_ppm, "%s_p%d.ppm", prefijo, p);
    int ok_archivo = 0;
    if (ncp > 0 && (size_t)ncp < sizeof salida_ppm) {
        FILE *outf = fopen(salida_ppm, "wb");
        if (outf) {
            int okw = fprintf(outf, "P6\n%d %d\n255\n", pag.wpx, pag.hpx) > 0 &&
                      fwrite(pag.datos, 1, pag.nbytes, outf) == pag.nbytes;
            int e = errno;
            if (fclose(outf) != 0) { okw = 0; e = errno; }
            if (!okw) { unlink(salida_ppm); errno = e ? e : EIO; }
            else ok_archivo = 1;
        }
    }
    free(pag.datos);
    if (!ok_archivo) {
        evento_error("pagina", p, strerror(errno));
        return 2;
    }
    evento_pagina(p, s_pag, pag.pw, pag.ph, pag.wpx, pag.hpx);
    return 1;
}

int main(int argc, char **argv) {
    if (argc < 5) {
        fprintf(stderr, "uso: %s FICHERO.pdf LADO_PX PREFIJO PAGINA [PAGINA...]\n", argv[0]);
        return 2;
    }
    const char *fichero = argv[1];
    const char *prefijo = argv[3];
    int lado = 0;
    if (!parsear_entero(argv[2], 1, 999999999L, &lado)) {
        fprintf(stderr, "%s: LADO_PX inválido: %s\n", argv[0], argv[2]);
        return 2;
    }
    char *lector = ruta_lector(argv[0]);
    if (!lector) {
        fprintf(stderr, "%s: sin memoria\n", argv[0]);
        return 2;
    }

    signal(SIGPIPE, SIG_IGN);
    struct opciones op = leer_opciones();

    printf("{\"paso\":\"motor\",\"nombre\":\"Corchete\",\"version\":\"0.21\"}\n");
    fflush(stdout);

    /* El lienzo del motor es de 1024 x 1024 (LADO_MAX en generador/pdfparse.py).
     * Por encima devolvería una imagen estropeada: mejor un error claro. */
    if (lado > LADO_MAXIMO) {
        evento_error("abrir", 0, "Corchete dibuja como mucho a 1024 px de lado");
        free(lector);
        return 1;
    }

    if (access(lector, X_OK) != 0) {
        int e = errno;
        char msg[256];
        snprintf(msg, sizeof msg, "no se pudo ejecutar el lector en Brainfuck (%s)", strerror(e));
        evento_error("abrir", 0, msg);
        free(lector);
        return 1;
    }

    int nargs = argc - 4;
    int *pags = NULL;
    int todos_validos = 1;
    if (nargs > 0) {
        pags = malloc((size_t)nargs * sizeof *pags);
        if (!pags) todos_validos = 0;
        for (int j = 0; j < nargs && pags; j++) {
            int p = 0;
            if (!parsear_entero(argv[4 + j], 1, INT_MAX, &p)) {
                todos_validos = 0;
                pags[j] = 0;
            } else {
                pags[j] = p;
            }
        }
    }
    int fallos = 0;
    int desde = 0;
    int abrir_hecho = 0;
    int fd_entrada = -1;

    int sesion_on = 1;
    int sesion_forzar = 0;
    const char *env_ses = getenv("CORCHETE_SESION");
    if (env_ses && strcmp(env_ses, "0") == 0) sesion_on = 0;
    if (env_ses && strcmp(env_ses, "1") == 0) sesion_forzar = 1;

    /* Modo rangos (protocolo interactivo): activo por defecto. El host no
     * copia ni analiza el PDF: lo abre y sirve las peticiones BFRANG con
     * pread sobre el original. Si el lector no saluda con BFSES a tiempo
     * (binario antiguo o sin soporte), se vuelve a la vía clásica para PDFs
     * que quepan en CORCHETE_MAX_PDF; para los mayores se informa de error,
     * nunca se truncan. Se desactiva con CORCHETE_RANGO=0,
     * CORCHETE_RANGOS=0, CORCHETE_SESION=0 o CORCHETE_SESION=1. */
    int rangos_on = 1;
    int bandera_rango = leer_bandera("CORCHETE_RANGO");
    if (bandera_rango < 0) bandera_rango = leer_bandera("CORCHETE_RANGOS");
    if (bandera_rango >= 0) rangos_on = bandera_rango > 0;
    if (env_ses && strcmp(env_ses, "1") == 0) rangos_on = 0;
    if (env_ses && strcmp(env_ses, "0") == 0) rangos_on = 0;

    /* Camino por rangos: sesión interactiva con lectura del PDF original. */
    if (rangos_on && pags && todos_validos && nargs >= 1) {
        int fd_pdf = open(fichero, O_RDONLY);
        struct stat st_pdf;
        if (fd_pdf >= 0 && fstat(fd_pdf, &st_pdf) == 0 && st_pdf.st_size >= 0) {
            long long tam_pdf = (long long)st_pdf.st_size;
            struct sesion_rango sr;
            if (sesion_rango_abrir(&sr, lector, fd_pdf, tam_pdf, lado, &op)) {
                int paginas_r = 0;
                double s_abrir_r = 0;
                if (sesion_rango_contar(&sr, &paginas_r, &s_abrir_r)) {
                    evento_abrir(s_abrir_r, paginas_r);
                    abrir_hecho = 1;
                    int viva = 1;
                    struct lectura lec = {lector, fichero, lado, &op};
                    int idx = 0;
                    while (idx < nargs) {
                        int r = sesion_rango_pagina(&sr, pags[idx], prefijo, &lec);
                        if (r == 1) {
                            idx++;
                            desde = idx;
                            continue;
                        }
                        if (r == 2) {
                            /* Error local escribiendo el PPM: la sesión sigue. */
                            fallos++;
                            idx++;
                            desde = idx;
                            continue;
                        }
                        /* Sesión rota: ya emitió el error de esta página. */
                        fallos++;
                        idx++;
                        desde = idx;
                        viva = 0;
                        break;
                    }
                    cerrar_sesion_rango(&sr, viva);
                } else {
                    cerrar_sesion_rango(&sr, 0);
                }
            }
            close(fd_pdf);
        } else if (fd_pdf >= 0) {
            close(fd_pdf);
        }
    }

    size_t tam_pdf = 0;
    if (!abrir_hecho) {
        fd_entrada = preparar_entrada(fichero, op.max_pdf, &tam_pdf);
        if (fd_entrada < 0) {
            if (errno == EFBIG)
                evento_error("abrir", 0,
                             "PDF demasiado grande para la vía clásica y el lector no aceptó el modo rangos");
            else
                evento_error("abrir", 0, strerror(errno));
            free(pags);
            free(lector);
            return 1;
        }

        /* Apertura clásica: modo consulta ("LADO 0 LEN\n" + PDF), sin dibujar. */
        int paginas = 0;
        if (escribir_cabecera(fd_entrada, lado, 0, tam_pdf) != 0) {
            evento_error("abrir", 0, strerror(errno));
            close(fd_entrada);
            free(pags);
            free(lector);
            return 1;
        }
        struct buffer salida = {0};
        double s_abrir = 0;
        int estado = 0;
        const char *motivo = NULL;
        if (ejecutar_lector(fd_entrada, lector, &salida, &s_abrir, &estado,
                            &op, &motivo) != 0) {
            evento_error("abrir", 0, motivo ? motivo : strerror(errno));
            free(salida.datos);
            close(fd_entrada);
            free(pags);
            free(lector);
            return 1;
        }
        if (!WIFEXITED(estado) || WEXITSTATUS(estado) != 0) {
            char msg[160];
            describir_estado(estado, msg, sizeof msg);
            evento_error("abrir", 0, msg);
            free(salida.datos);
            close(fd_entrada);
            free(pags);
            free(lector);
            return 1;
        }
        char linea[256];
        size_t resto = 0;
        if (!separar_linea(&salida, linea, sizeof linea, &resto) ||
            !parsear_bfpag(linea, &paginas)) {
            evento_error("abrir", 0, "el lector no devolvió el número de páginas");
            free(salida.datos);
            close(fd_entrada);
            free(pags);
            free(lector);
            return 1;
        }
        evento_abrir(s_abrir, paginas);
        free(salida.datos);
    }

    if (!abrir_hecho && pags && sesion_on && todos_validos && nargs <= 62 &&
        (nargs >= 2 || sesion_forzar)) {
        /* Sesión BF en lote (v2): cabecera con cola + PDF completo. */
        int fd_ses = preparar_entrada_sesion(fichero, lado, pags, nargs,
                                             op.max_pdf);
        if (fd_ses >= 0) {
            int usado = sesion_paginas(lector, fd_ses, pags, nargs, prefijo,
                                       &fallos, &desde, &op);
            close(fd_ses);
            if (!usado) desde = 0;
        }
    }

    if (desde < nargs && fd_entrada < 0) {
        /* Fallback proceso-por-página tras una sesión interactiva rota. */
        fd_entrada = preparar_entrada(fichero, op.max_pdf, &tam_pdf);
        if (fd_entrada < 0) {
            int p_actual = pags && desde < nargs ? pags[desde] : 0;
            if (errno == EFBIG)
                evento_error("pagina", p_actual,
                             "PDF demasiado grande para la vía clásica y el lector no aceptó el modo rangos");
            else
                evento_error("pagina", p_actual, strerror(errno));
            for (int ji = desde; ji < nargs; ji++) fallos++;
            desde = nargs;
        }
    }

    for (int ji = desde; ji < nargs; ji++) {
        int i = 4 + ji;
        int p = 0;
        if (!parsear_entero(argv[i], 1, INT_MAX, &p)) {
            evento_error("pagina", 0, "página inválida (debe ser un entero positivo)");
            fallos++;
            continue;
        }
        char salida_ppm[4096];
        int nc = snprintf(salida_ppm, sizeof salida_ppm, "%s_p%d.ppm", prefijo, p);
        if (nc < 0 || (size_t)nc >= sizeof salida_ppm) {
            evento_error("pagina", p, "ruta de salida demasiado larga");
            fallos++;
            continue;
        }
        if (escribir_cabecera(fd_entrada, lado, p, tam_pdf) != 0) {
            evento_error("pagina", p, strerror(errno));
            fallos++;
            continue;
        }
        struct buffer salida = {0};
        double s = 0;
        int estado = 0;
        const char *motivo = NULL;
        if (ejecutar_lector(fd_entrada, lector, &salida, &s, &estado,
                            &op, &motivo) != 0) {
            evento_error("pagina", p, motivo ? motivo : strerror(errno));
            free(salida.datos);
            fallos++;
            continue;
        }
        if (!WIFEXITED(estado) || WEXITSTATUS(estado) != 0) {
            char msg[160];
            describir_estado(estado, msg, sizeof msg);
            evento_error("pagina", p, msg);
            free(salida.datos);
            fallos++;
            continue;
        }
        char linea[256];
        size_t resto = 0;
        if (!separar_linea(&salida, linea, sizeof linea, &resto)) {
            evento_error("pagina", p, "el lector no devolvió metadatos");
            free(salida.datos);
            fallos++;
            continue;
        }
        int pw = 0, ph = 0, wpx = 0, hpx = 0;
        if (!parsear_bfpts(linea, &pw, &ph, &wpx, &hpx)) {
            evento_error("pagina", p, "el lector no devolvió metadatos");
            free(salida.datos);
            fallos++;
            continue;
        }
        const unsigned char *payload = salida.datos + resto;
        size_t payload_len = salida.len - resto;
        int ww = 0, hh = 0;
        size_t datos_off = 0;
        if (!leer_cabecera_ppm(payload, payload_len, &ww, &hh, &datos_off) ||
            ww != wpx || hh != hpx) {
            evento_error("pagina", p, "salida PPM del lector inválida");
            free(salida.datos);
            fallos++;
            continue;
        }
        size_t ancho = (size_t)ww, alto = (size_t)hh;
        if (ancho > ((size_t)-1) / 3 / alto || payload_len - datos_off != ancho * alto * 3) {
            evento_error("pagina", p, "salida PPM del lector inválida");
            free(salida.datos);
            fallos++;
            continue;
        }
        /* La escritura del PPM final (cabecera incluida) queda fuera del tiempo medido `s`. */
        if (escribir_ppm(salida_ppm, payload, payload_len) != 0) {
            evento_error("pagina", p, strerror(errno));
            free(salida.datos);
            fallos++;
            continue;
        }
        evento_pagina(p, s, pw, ph, wpx, hpx);
        free(salida.datos);
    }

    if (fd_entrada >= 0) close(fd_entrada);
    free(pags);
    free(lector);
    return fallos ? 1 : 0;
}
