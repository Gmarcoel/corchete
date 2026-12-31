/*
 * host.c: lo que Brainfuck no puede hacer solo.
 *
 * Brainfuck lee de la entrada y escribe en la salida, y ya. Aquí se abre el
 * fichero, se arranca el motor, se le dan los octetos que pide, se mira el
 * reloj y se guarda el dibujo. Del PDF no se entiende nada: eso es cosa del
 * motor.
 *
 *   lector-fast FICHERO.pdf LADO_PX PREFIJO PAGINA [PAGINA...]
 *
 * Escribe PREFIJO_pN.ppm y una línea JSON por paso (motor, abrir, pagina).
 * Sale con 0 si todo fue bien, 1 si algo falló y 2 si se le llamó mal.
 *
 * Lo que se dicen:
 *   host   "0 LADO 0 TAMANO\n"         al empezar
 *   motor  "BFSES\n"                   aquí estoy
 *   motor  "BFRANG DESDE CUANTOS\n"    dame ese trozo del fichero (DESDE va del
 *                                      revés, primero las unidades)
 *   host   diez cifras y los octetos
 *   host   "PAGINA 0\n"                ¿cuántas hay?
 *   motor  "BFPAG N\n"
 *   host   "PAGINA N\n"                dibuja la N entera
 *          "PAGINA N K T\n"            solo su franja K de T
 *          "PAGINA N K 0\n"            solo su baldosa K, desde 1
 *          "PAGINA N K 10Z\n"          lo mismo, Z veces más grande y reducida
 *   motor  "BFFINO Z\n"                voy a repetirla así, a baldosas
 *   host   "\n"
 *   motor  "BFPTS PW PH W H x y w h\n" y w * h píxeles: la página mide PW x PH
 *                                      puntos y W x H píxeles, y esto va en x, y
 */
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define LIENZO 1024             /* lo más que dibuja el motor de una vez */
#define LADO_MAXIMO 8192        /* y a baldosas de ese tamaño */
#define OBREROS 64

/* Una página lenta se reparte si el motor ya ha terminado de leer: tiene que
 * llevar callada esta parte del tiempo. Si luego lee más de esto, se deshace. */
#define CALLADO 0.25
#define LEE_MAX (8L * 262144)
#define FINO 100                /* `franjas` de las baldosas finas, más Z */

static const char *fichero, *lector;
static int lado, fd_pdf;
static long long tam_pdf;
static long plazo_ms, memoria_mb, franjas, franjas_ms, franjas_nice;
static pid_t grupo;             /* el de los motores: ver vigila() */

static double ahora(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

static int entero(const char *s, long min, long max, long *n) {
    char *fin;
    errno = 0;
    long v = strtol(s, &fin, 10);
    if (errno || fin == s || *fin || v < min || v > max) return 0;
    *n = v;
    return 1;
}

static long ajuste(const char *nombre, long defecto, long min, long max) {
    const char *s = getenv(nombre);
    long n = defecto;
    if (s) (void)entero(s, min, max, &n);
    return n;
}

static void error_json(const char *paso, long n, const char *msg) {
    printf("{\"paso\":\"%s\"", paso);
    if (n > 0) printf(",\"n\":%ld", n);
    printf(",\"error\":\"%s\"}\n", msg);
    fflush(stdout);
}

/* --- un motor --- */
struct motor {
    _Atomic pid_t pid;          /* 0: no está en marcha */
    int in, out;
    double limite;              /* cuándo se da por colgado */
    long long servido;          /* octetos del PDF que lleva leídos */
    size_t pos, len;
    char buf[65536];
};

struct imagen {
    int pw, ph;
    _Atomic int w, h;
    unsigned char *datos;       /* lado * lado * 3 */
};

static int escribe(int fd, const char *p, size_t n) {
    while (n) {
        ssize_t w = write(fd, p, n);
        if (w < 0 && errno == EINTR) continue;
        if (w <= 0) return 0;
        p += w;
        n -= (size_t)w;
    }
    return 1;
}

/* 1 si hay algo que leer antes de `hasta` */
static int espera(struct motor *m, double hasta) {
    if (m->pos < m->len) return 1;
    for (;;) {
        double queda = hasta - ahora();
        struct pollfd p = {m->out, POLLIN, 0};
        int r = poll(&p, 1, queda > 0 ? (int)(queda * 1000) + 1 : 0);
        if (r > 0) return 1;
        if (r == 0 && ahora() >= hasta) return 0;
        if (r < 0 && errno != EINTR) return 0;
    }
}

static int llena(struct motor *m) {
    ssize_t r;
    if (m->pos < m->len) return 1;
    if (!espera(m, m->limite) || ahora() >= m->limite) return 0;
    do r = read(m->out, m->buf, sizeof m->buf); while (r < 0 && errno == EINTR);
    m->pos = 0;
    m->len = r > 0 ? (size_t)r : 0;
    return r > 0;
}

static int lee(struct motor *m, unsigned char *a, size_t n) {
    while (n) {
        if (!llena(m)) return 0;
        size_t k = m->len - m->pos < n ? m->len - m->pos : n;
        memcpy(a, m->buf + m->pos, k);
        m->pos += k;
        a += k;
        n -= k;
    }
    return 1;
}

static int linea(struct motor *m, char *l, size_t tam) {
    for (size_t n = 0; n < tam; n++) {
        if (!lee(m, (unsigned char *)l + n, 1)) return 0;
        if (l[n] == '\n') { l[n] = 0; return 1; }
    }
    return 0;
}

static void cierra(struct motor *m) {
    if (!m->pid) return;
    (void)kill(m->pid, SIGKILL);
    while (waitpid(m->pid, NULL, 0) < 0 && errno == EINTR) {}
    m->pid = 0;
    close(m->in);
    close(m->out);
}

static int abre(struct motor *m, int nice) {
    static pthread_mutex_t uno = PTHREAD_MUTEX_INITIALIZER;
    int a[2], b[2];
    pid_t pid = -1;
    /* de uno en uno: que ningún motor herede los tubos de otro */
    pthread_mutex_lock(&uno);
    if (pipe(a) == 0) {
        if (pipe(b) == 0) {
            for (int i = 0; i < 2; i++) {
                (void)fcntl(a[i], F_SETFD, FD_CLOEXEC);
                (void)fcntl(b[i], F_SETFD, FD_CLOEXEC);
            }
            pid = fork();
            if (pid == 0) {
                struct rlimit r;
                r.rlim_cur = r.rlim_max = (rlim_t)memoria_mb << 20;
                (void)setrlimit(RLIMIT_AS, &r);
                (void)setrlimit(RLIMIT_DATA, &r);
                (void)setpgid(0, grupo);
                if (nice) (void)setpriority(PRIO_PROCESS, 0, nice);
                if (dup2(a[0], 0) == 0 && dup2(b[1], 1) == 1)
                    execl(lector, lector, (char *)NULL);
                _exit(127);
            }
            close(b[1]);
            if (pid < 0) close(b[0]);
        }
        close(a[0]);
        if (pid < 0) close(a[1]);
    }
    pthread_mutex_unlock(&uno);
    if (pid < 0) return 0;
    char l[64];
    m->in = a[1];
    m->out = b[0];
    m->pos = m->len = 0;
    m->servido = 0;
    m->limite = ahora() + (double)plazo_ms / 1000;
    m->pid = pid;
    int n = snprintf(l, sizeof l, "0 %d 0 %lld\n", lado, tam_pdf);
    if (escribe(m->in, l, (size_t)n) && linea(m, l, sizeof l) && !strcmp(l, "BFSES"))
        return 1;
    cierra(m);
    return 0;
}

/* "DESDE CUANTOS": el trozo del fichero que ha pedido */
static int sirve(struct motor *m, const char *s) {
    long long desde = 0, peso = 1, n;
    char b[65536];
    for (; *s >= '0' && *s <= '9' && peso < LLONG_MAX / 100; s++, peso *= 10)
        desde += (*s - '0') * peso;
    n = atoll(s);
    if (desde > tam_pdf) desde = tam_pdf;
    if (n > tam_pdf - desde) n = tam_pdf - desde;
    if (n < 0) n = 0;
    m->servido += n;
    snprintf(b, sizeof b, "%010lld", n);
    if (!escribe(m->in, b, 10)) return 0;
    while (n > 0) {
        ssize_t r = pread(fd_pdf, b, n < (long long)sizeof b ? (size_t)n : sizeof b, desde);
        if (r < 0 && errno == EINTR) continue;
        if (r <= 0 || !escribe(m->in, b, (size_t)r)) return 0;
        desde += r;
        n -= r;
    }
    return 1;
}

static const char *callado(const struct motor *m) {
    return ahora() >= m->limite ? "tiempo límite del lector excedido"
                                : "el lector cerró la sesión antes de tiempo";
}

/* Coloca en la imagen el trozo que llega */
static const char *recibe(struct motor *m, const char *l, struct imagen *im) {
    int pw, ph, W, H, x, y, w, h;
    if (sscanf(l, "BFPTS %d %d %d %d %d %d %d %d", &pw, &ph, &W, &H, &x, &y, &w, &h) != 8 ||
        pw < 1 || ph < 1 || W < 1 || H < 1 || W > lado || H > lado ||
        x < 0 || y < 0 || w < 0 || h < 0 || w > LIENZO || h > LIENZO)
        return "el lector no devolvió metadatos";
    int fuera = x > W - w || y > H - h;     /* una baldosa que sobraba */
    for (int f = 0; f < h; f++) {
        unsigned char tira[LIENZO * 3];
        if (!lee(m, fuera ? tira : im->datos + ((size_t)(y + f) * (size_t)W + (size_t)x) * 3,
                 (size_t)w * 3))
            return callado(m);
    }
    im->pw = pw;
    im->ph = ph;
    im->h = H;
    im->w = W;
    return NULL;
}

/* --- varios motores para una página --- */
struct equipo {
    int n;                      /* obreros en marcha; 0: ninguno */
    long pagina;
    int franjas;                /* cuántas; 0: a baldosas; FINO + Z: finas */
    int total, lados, paso;     /* trozos, y lo que ocupa cada baldosa */
    atomic_int siguiente, hechos, mal;
    struct motor *otro;         /* el que la dibuja entera: se corta si ganan */
    struct imagen im;
    pthread_t hilo[OBREROS];
    struct motor m[OBREROS];
};

struct reparto {
    struct equipo *e;
    long pagina;
};

static void reparte(struct equipo *e, long pagina, int n, int franjas_, struct motor *otro);
static int recoge(struct equipo *e, int corta);

/* Da una orden y atiende al motor hasta que conteste. Con `e`, si la página
 * tarda, la reparte entre más motores. NULL si ha ido bien, o el motivo. */
static const char *pide(struct motor *m, const char *orden, struct imagen *im,
                        long *paginas, struct equipo *e, long pagina) {
    char l[256];
    double t = ahora(), leido = t, toca = t + (double)franjas_ms / 1000;
    long long marca = 0;
    m->limite = t + (double)plazo_ms / 1000;
    if (!escribe(m->in, orden, strlen(orden))) return callado(m);
    for (;;) {
        if (e && !e->n) {
            double ya = t + (leido - t) / (1 - CALLADO);
            if (ya < toca) ya = toca;
            if (ya < m->limite && !espera(m, ya)) {
                reparte(e, pagina, (int)franjas, (int)franjas, m);
                marca = m->servido;
                if (!e->n) e = NULL;
            }
        }
        if (!linea(m, l, sizeof l)) return callado(m);
        if (!strncmp(l, "BFRANG ", 7)) {
            if (!sirve(m, l + 7)) return "no se pudo leer el PDF";
            leido = ahora();
            if (e && e->n && e->franjas < FINO && m->servido - marca > LEE_MAX) {
                (void)recoge(e, 1);
                toca = leido + (double)franjas_ms / 1000;
            }
        } else if (!strncmp(l, "BFFINO ", 7)) {
            if (e && e->n) (void)recoge(e, 1);
            if (e) reparte(e, pagina, (int)franjas, FINO + atoi(l + 7), m);
            if (!escribe(m->in, "\n", 1)) return callado(m);
        } else if (paginas && sscanf(l, "BFPAG %ld", paginas) == 1) {
            return NULL;
        } else if (*l) {
            return im ? recibe(m, l, im) : "el lector no devolvió el número de páginas";
        }
    }
}

struct puesto { struct equipo *e; struct motor *m; };

static void *obrero(void *a) {
    struct puesto s = *(struct puesto *)a;
    struct equipo *e = s.e;
    int k, baldosas = !e->franjas || e->franjas > FINO;
    long hay;
    free(a);
    int bien = s.m->pid || abre(s.m, e->franjas ? (int)franjas_nice : 0);
    if (!e->pagina) {           /* solo ir abriendo */
        if (bien && pide(s.m, "PAGINA 0\n", NULL, &hay, NULL, 0)) cierra(s.m);
        return NULL;
    }
    while (bien && !e->mal && (k = e->siguiente++) < e->total) {
        char orden[96];
        int col = k / e->lados, fila = k % e->lados;
        /* en cuanto se sabe lo que mide, las baldosas que sobran no se piden */
        if (baldosas && e->im.w && (col * e->paso >= e->im.w || fila * e->paso >= e->im.h)) {
            e->hechos++;
            continue;
        }
        snprintf(orden, sizeof orden, "PAGINA %ld %d %d\n", e->pagina,
                 baldosas ? col + 8 * fila + 1 : k, e->franjas);
        bien = !pide(s.m, orden, &e->im, NULL, NULL, 0);
        if (bien && ++e->hechos == e->total && e->otro) (void)kill(e->otro->pid, SIGKILL);
    }
    if (!bien && !e->mal++) {   /* sin este trozo los demás no valen */
        for (int i = 0; i < OBREROS; i++)
            if (e->m[i].pid) (void)kill(e->m[i].pid, SIGKILL);
    }
    return NULL;
}

static void reparte(struct equipo *e, long pagina, int n, int cuantas, struct motor *otro) {
    e->pagina = pagina;
    e->franjas = cuantas;
    int z = cuantas > FINO ? cuantas - FINO : 1;
    e->paso = LIENZO / z;
    e->lados = (lado + e->paso - 1) / e->paso;
    e->total = cuantas && cuantas < FINO ? cuantas : e->lados * e->lados;
    if (n > e->total) n = e->total;
    e->otro = otro;
    e->siguiente = e->hechos = e->mal = 0;
    e->im.w = e->im.h = 0;
    if (!e->im.datos && !(e->im.datos = malloc((size_t)lado * (size_t)lado * 3))) return;
    for (e->n = 0; e->n < n; e->n++) {
        struct puesto *s = malloc(sizeof *s);
        if (!s) break;
        s->e = e;
        s->m = &e->m[e->n];
        if (pthread_create(&e->hilo[e->n], NULL, obrero, s)) { free(s); break; }
    }
}

/* Espera a que acaben, o con `corta` los para. 1 si la página está entera. */
static int recoge(struct equipo *e, int corta) {
    int n = e->n;
    if (corta) {
        e->mal++;
        for (int i = 0; i < n; i++) if (e->m[i].pid) (void)kill(e->m[i].pid, SIGKILL);
    }
    for (int i = 0; i < n; i++) pthread_join(e->hilo[i], NULL);
    for (int i = 0; i < n; i++) if (e->franjas || e->mal) cierra(&e->m[i]);
    e->n = 0;
    return e->hechos == e->total && e->im.w;
}

/* --- lo demás --- */

/* Un proceso que no hace nada, salvo parar los motores si esto se muere: el
 * tubo se cierra solo, pase lo que pase. */
static void vigila(void) {
    int t[2];
    char c;
    if (pipe(t)) return;
    (void)fcntl(t[1], F_SETFD, FD_CLOEXEC);
    (void)fcntl(t[0], F_SETFD, FD_CLOEXEC);
    grupo = fork();
    if (grupo == 0) {
        (void)setpgid(0, 0);
        for (int i = 0; i < 3; i++) close(i);
        close(t[1]);
        while (read(t[0], &c, 1) < 0 && errno == EINTR) {}
        (void)kill(0, SIGKILL);
        _exit(0);
    }
    if (grupo < 0) grupo = 0;
    else (void)setpgid(grupo, grupo);
    close(t[0]);
}

static int guarda(const char *prefijo, long p, const struct imagen *im) {
    char nombre[4096];
    int n = snprintf(nombre, sizeof nombre, "%s_p%ld.ppm", prefijo, p);
    if (n < 0 || (size_t)n >= sizeof nombre) { errno = ENAMETOOLONG; return 0; }
    FILE *f = fopen(nombre, "wb");
    if (!f) return 0;
    size_t tam = (size_t)im->w * (size_t)im->h * 3;
    int bien = fprintf(f, "P6\n%d %d\n255\n", im->w, im->h) > 0 &&
               fwrite(im->datos, 1, tam, f) == tam;
    if (fclose(f)) bien = 0;
    if (!bien) unlink(nombre);
    return bien;
}

/* Dibuja la página p y dice cómo ha ido */
static int pagina(struct motor *m, struct equipo *e, long p, const char *prefijo) {
    static struct imagen entera;
    const struct imagen *im = &entera;
    const char *mal = NULL;
    char orden[64];
    double t = ahora();
    if (lado > LIENZO) {
        if (e->n) (void)recoge(e, 0);       /* los que se estaban abriendo */
        reparte(e, p, franjas > 1 ? (int)franjas : 1, 0, NULL);
        im = &e->im;
        if (!recoge(e, 0)) mal = "no se pudo dibujar la página a trozos";
    } else if (!entera.datos && !(entera.datos = malloc((size_t)lado * (size_t)lado * 3))) {
        mal = "sin memoria";
    } else if (!m->pid && !abre(m, 0)) {
        mal = "no se pudo abrir otra sesión";
    } else {
        snprintf(orden, sizeof orden, "PAGINA %ld\n", p);
        mal = pide(m, orden, &entera, NULL, franjas > 1 ? e : NULL, p);
        if (e->n) {             /* si el entero ha fallado, valen las franjas */
            int todas = recoge(e, !mal);
            if (mal && todas) { mal = NULL; im = &e->im; cierra(m); }
            else if (todas) cierra(m);
        }
        if (mal) cierra(m);
    }
    t = ahora() - t;
    if (!mal && !guarda(prefijo, p, im)) mal = strerror(errno);
    if (mal) { error_json("pagina", p, mal); return 0; }
    printf("{\"paso\":\"pagina\",\"n\":%ld,\"s\":%.6f,\"pt\":[%d,%d],\"px\":[%d,%d]}\n",
           p, t, im->pw, im->ph, im->w, im->h);
    fflush(stdout);
    return 1;
}

int main(int argc, char **argv) {
    static struct motor m;
    static struct equipo e;
    static char ruta[4096];
    long n = 0;
    if (argc < 5 || !entero(argv[2], 1, INT_MAX, &n)) {
        fprintf(stderr, "uso: %s FICHERO.pdf LADO_PX PREFIJO PAGINA [PAGINA...]\n", argv[0]);
        return 2;
    }
    fichero = argv[1];
    lado = (int)n;
    /* el motor está al lado de este programa */
    const char *nombre = getenv("CORCHETE_LECTOR"), *barra = strrchr(argv[0], '/');
    snprintf(ruta, sizeof ruta, "%.*s%s", barra ? (int)(barra - argv[0]) + 1 : 2,
             barra ? argv[0] : "./", nombre && *nombre ? nombre : "lector_fast");
    lector = ruta;
    n = sysconf(_SC_NPROCESSORS_ONLN);
    plazo_ms = ajuste("CORCHETE_TIMEOUT_MS", 300000, 1, 3600000);
    memoria_mb = ajuste("CORCHETE_MEMORIA_MB", 3072, 16, 262144);
    franjas = ajuste("CORCHETE_FRANJAS", n > 16 ? 16 : n, 0, OBREROS);
    franjas_ms = ajuste("CORCHETE_FRANJAS_MS", 1000, 0, 3600000);
    franjas_nice = ajuste("CORCHETE_FRANJAS_NICE", 10, 0, 19);

    printf("{\"paso\":\"motor\",\"nombre\":\"Corchete\",\"version\":\"0.22\"}\n");
    fflush(stdout);
    struct stat st;
    const char *mal = NULL;
    if (lado > LADO_MAXIMO) mal = "Corchete dibuja como mucho a 8192 px de lado";
    else if (access(lector, X_OK)) mal = "no se pudo ejecutar el lector en Brainfuck";
    else if ((fd_pdf = open(fichero, O_RDONLY | O_CLOEXEC)) < 0 || fstat(fd_pdf, &st)) mal = strerror(errno);
    else if (!S_ISREG(st.st_mode)) mal = "no es un fichero";
    if (mal) { error_json("abrir", 0, mal); return 1; }
    tam_pdf = (long long)st.st_size;
    signal(SIGPIPE, SIG_IGN);
    vigila();

    double t = ahora();
    if (lado > LIENZO) reparte(&e, 0, franjas > 1 ? (int)franjas : 1, 0, NULL);
    mal = abre(&m, 0) ? pide(&m, "PAGINA 0\n", NULL, &n, NULL, 0) : "el lector no arranca";
    int fallos = mal != NULL;
    if (mal) {
        error_json("abrir", 0, mal);
    } else {
        printf("{\"paso\":\"abrir\",\"s\":%.6f,\"paginas\":%ld}\n", ahora() - t, n);
        fflush(stdout);
        for (int i = 4; i < argc; i++) {
            if (!entero(argv[i], 1, INT_MAX, &n)) {
                error_json("pagina", 0, "página inválida (debe ser un entero positivo)");
                fallos++;
            } else if (!pagina(&m, &e, n, argv[3])) {
                fallos++;
            }
        }
    }
    /* al salir se cierra el tubo de vigila() y con él, los motores */
    return fallos ? 1 : 0;
}
