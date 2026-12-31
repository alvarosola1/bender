/* tinyasr_cli: transcribe un WAV 16 kHz mono PCM16 con tinyasr (file API).
 *
 * Uso:
 *   tinyasr_cli --models DIR --lang es [--beam 4] [--threads N] [--para] [--json] ARCHIVO.wav
 *
 * DIR debe contener: <algo>.tzf (modelo ASR), silero_vad.onnx y opcionalmente tinypar.tpar.
 * Salida: transcripción en stdout (texto plano, o JSON con --json). Tiempos a stderr.
 * Códices: 0 OK, 1 error, 2 uso.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "tinyasr.h"

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

/* ---- lector WAV mínimo: PCM 16 bits, mono, 16 kHz ---- */
static uint32_t rd32(const uint8_t *p) { return p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24); }
static uint16_t rd16(const uint8_t *p) { return p[0] | (p[1] << 8); }

typedef struct {
    float *samples;
    size_t n;          /* nº de muestras */
    double seconds;
} wav_t;

static int wav_read(const char *path, wav_t *out) {
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "tinyasr_cli: no se abre %s: %s\n", path, strerror(errno)); return -1; }
    static uint8_t buf[1 << 22]; /* 4 MiB mapeados por bloques */
    size_t have = 0;
    /* cabecera RIFF */
    uint8_t hdr[12];
    if (fread(hdr, 1, 12, f) != 12 || memcmp(hdr, "RIFF", 4) || memcmp(hdr + 8, "WAVE", 4)) {
        fprintf(stderr, "tinyasr_cli: %s no es RIFF/WAVE\n", path); fclose(f); return -1;
    }
    int got_fmt = 0;
    uint16_t fmt_tag = 1, channels = 0, bits = 0;
    uint32_t rate = 0;
    /* lista completa de chunks en memoria (los WAV de Bender son de <=25 min: ~46 MB max) */
    uint8_t *data = NULL; size_t data_len = 0;
    for (;;) {
        uint8_t ch[8];
        if (fread(ch, 1, 8, f) != 8) break;
        uint32_t sz = rd32(ch + 4);
        if (!memcmp(ch, "fmt ", 4)) {
            uint8_t fb[16];
            size_t rn = sz < 16 ? sz : 16;
            if (fread(fb, 1, rn, f) != rn) { fclose(f); free(data); return -1; }
            fmt_tag = rd16(fb); channels = rd16(fb + 2); rate = rd32(fb + 4); bits = rd16(fb + 14);
            got_fmt = 1;
            if (sz > 16) { if (fseek(f, sz - 16, SEEK_CUR)) break; }
        } else if (!memcmp(ch, "data", 4)) {
            data = malloc(sz ? sz : 1);
            if (!data) { fprintf(stderr, "tinyasr_cli: sin memoria\n"); fclose(f); return -1; }
            size_t rd = fread(data, 1, sz, f);
            /* recorta al múltiplo de 2 bytes si hace falta */
            if (rd & 1) rd--;
            data_len = rd;
            if (sz > rd && sz - rd > 0 && feof(f)) { /* chunk truncado: ok */ }
            else if (sz & 1) { if (fseek(f, 1, SEEK_CUR)) break; }
        } else {
            if (fseek(f, (sz + (sz & 1)), SEEK_CUR)) break;
        }
    }
    fclose(f);
    if (!got_fmt || !data) { fprintf(stderr, "tinyasr_cli: WAV incompleto\n"); free(data); return -1; }
    if (fmt_tag != 1 && fmt_tag != 3) { fprintf(stderr, "tinyasr_cli: WAV no PCM (tag %u)\n", fmt_tag); free(data); return -1; }
    if (channels != 1 || rate != 16000 || (fmt_tag == 1 && bits != 16) || (fmt_tag == 3 && bits != 32)) {
        fprintf(stderr, "tinyasr_cli: se espera 16 kHz mono s16le/f32le; el WAV tiene %u ch, %u bits, %u Hz, tag %u "
                        "(convierte antes: ffmpeg -ar 16000 -ac 1 -c:a pcm_s16le)\n", channels, bits, rate, fmt_tag);
        free(data); return -1;
    }
    size_t n = data_len / (fmt_tag == 1 ? 2 : 4);
    out->samples = malloc(n * sizeof(float));
    out->n = n;
    if (!out->samples) { free(data); return -1; }
    if (fmt_tag == 1) {
        int16_t *pcm = (int16_t *)data;
        for (size_t i = 0; i < n; i++) out->samples[i] = pcm[i] / 32768.0f;
    } else {
        float *pcm = (float *)data;
        memcpy(out->samples, pcm, n * sizeof(float));
    }
    out->seconds = (double)n / 16000.0;
    free(data);
    return 0;
}

/* ---- extracción de "text" de los JSON de piezas (array de objetos) ---- */
/* tinyasr_file_next devuelve: [{"text": "...", "start": s, "end": e}, ...] */
static void append_json_texts(const char *json, char **acc, size_t *acc_len, size_t *acc_cap) {
    const char *p = json;
    while ((p = strchr(p, '{'))) {
        const char *t = strstr(p, "\"text\"");
        if (!t) break;
        t = strchr(t + 6, ':');
        if (!t) break;
        t++;
        while (*t == ' ' || *t == '\n' || *t == '\r' || *t == '\t') t++;
        if (*t != '"') break;
        t++;
        const char *start = t;
        size_t raw_len = 0;
        while (*t && *t != '"') {
            if (*t == '\\') { t++; if (!*t) break; }
            t++;
            raw_len++;
        }
        /* copia con desescapado mínimo (\" \\ \n \t) */
        size_t need = raw_len + 2;
        if (*acc_len + need > *acc_cap) {
            *acc_cap = (*acc_cap ? *acc_cap * 2 : 4096);
            while (*acc_cap < *acc_len + need) *acc_cap *= 2;
            *acc = realloc(*acc, *acc_cap);
        }
        char *d = *acc + *acc_len;
        const char *s = start;
        while (s < t) {
            if (*s == '\\') {
                s++;
                switch (*s) {
                    case 'n': *d++ = '\n'; break;
                    case 't': *d++ = '\t'; break;
                    case 'r': break;
                    default: *d++ = *s; break;
                }
                s++;
            } else { *d++ = *s++; }
        }
        *d = 0;
        *acc_len += strlen(*acc + *acc_len);
        /* separador entre piezas */
        if ((*acc_len) > 0 && (*acc)[*acc_len - 1] != ' ' && (*acc)[*acc_len - 1] != '\n') {
            *(*acc + (*acc_len)++) = ' ';
            (*acc)[*acc_len] = 0;
        }
        p = t;
    }
}

int main(int argc, char **argv) {
    const char *models_dir = NULL, *lang = NULL, *para_path = NULL;
    uint32_t beam = 4, threads = 0;
    int use_para = 0, as_json = 0;
    const char *wav_path = NULL;

    for (int i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (!strcmp(a, "--models") && i + 1 < argc) models_dir = argv[++i];
        else if (!strcmp(a, "--lang") && i + 1 < argc) lang = argv[++i];
        else if (!strcmp(a, "--beam") && i + 1 < argc) beam = (uint32_t)strtoul(argv[++i], NULL, 10);
        else if (!strcmp(a, "--threads") && i + 1 < argc) threads = (uint32_t)strtoul(argv[++i], NULL, 10);
        else if (!strcmp(a, "--para")) use_para = 1;
        else if (!strcmp(a, "--json")) as_json = 1;
        else if (!strcmp(a, "-h") || !strcmp(a, "--help")) {
            fprintf(stderr, "uso: %s --models DIR --lang es [--beam 4] [--threads N] [--para] [--json] ARCHIVO.wav\n", argv[0]);
            return 2;
        } else if (a[0] != '-') wav_path = a;
        else { fprintf(stderr, "tinyasr_cli: opción desconocida %s\n", a); return 2; }
    }
    if (!models_dir || !lang || !wav_path) {
        fprintf(stderr, "uso: %s --models DIR --lang es [--beam 4] [--threads N] [--para] [--json] ARCHIVO.wav\n", argv[0]);
        return 2;
    }

    /* localiza <x>.tzf y silero_vad.onnx dentro de models_dir */
    char asr_path[4096], vad_path[4096];
    static char para_buf[4096];
    {
        DIR *d = opendir(models_dir);
        if (!d) { fprintf(stderr, "tinyasr_cli: no se abre dir %s\n", models_dir); return 1; }
        struct dirent *e;
        int found_asr = 0, found_vad = 0;
        while ((e = readdir(d))) {
            size_t l = strlen(e->d_name);
            if (l > 4 && !strcmp(e->d_name + l - 4, ".tzf") && !found_asr) {
                snprintf(asr_path, sizeof asr_path, "%s/%s", models_dir, e->d_name); found_asr = 1;
            } else if (!strcmp(e->d_name, "silero_vad.onnx")) {
                snprintf(vad_path, sizeof vad_path, "%s/%s", models_dir, e->d_name); found_vad = 1;
            }
        }
        closedir(d);
        if (!found_asr) { fprintf(stderr, "tinyasr_cli: no hay .tzf en %s\n", models_dir); return 1; }
        if (!found_vad) { fprintf(stderr, "tinyasr_cli: no hay silero_vad.onnx en %s\n", models_dir); return 1; }
        if (use_para) {
            snprintf(para_buf, sizeof para_buf, "%s/tinypar.tpar", models_dir);
            para_path = para_buf;
        }
    }

    char err[512] = {0};
    double t0 = now_s();
    tinyasr_models *m = tinyasr_load_file(asr_path, vad_path, err, sizeof err);
    if (!m) { fprintf(stderr, "tinyasr_cli: load: %s\n", err[0] ? err : "desconocido"); return 1; }
    double t_load = now_s() - t0;
    if (threads > 0) tinyasr_set_threads(m, threads);
    if (use_para && para_path) {
        if (!tinyasr_set_para_file(m, para_path, err, sizeof err))
            fprintf(stderr, "tinyasr_cli: aviso tinypar: %s\n", err[0] ? err : "?");
    }

    wav_t wav;
    if (wav_read(wav_path, &wav) != 0) { tinyasr_free(m); return 1; }

    tinyasr_file *fobj = tinyasr_file_new(m, lang, beam, err, sizeof err);
    if (!fobj) { fprintf(stderr, "tinyasr_cli: file_new(%s): %s\n", lang, err[0] ? err : "desconocido"); free(wav.samples); tinyasr_free(m); return 1; }

    char *acc = calloc(1, 65536);
    size_t acc_len = 0, acc_cap = 65536;

    const size_t CHUNK = 16000 * 10; /* 10 s */
    double t_inf0 = now_s();
    for (size_t off = 0; off < wav.n; off += CHUNK) {
        size_t n = wav.n - off < CHUNK ? wav.n - off : CHUNK;
        tinyasr_file_push(fobj, wav.samples + off, n);
        const char *pieces;
        while ((pieces = tinyasr_file_next(fobj)) != NULL) append_json_texts(pieces, &acc, &acc_len, &acc_cap);
    }
    tinyasr_file_finish(fobj);
    const char *pieces;
    while ((pieces = tinyasr_file_next(fobj)) != NULL) append_json_texts(pieces, &acc, &acc_len, &acc_cap);
    double t_inf = now_s() - t_inf0;

    /* trim espacio final */
    while (acc_len > 0 && (acc[acc_len - 1] == ' ' || acc[acc_len - 1] == '\n')) acc[--acc_len] = 0;

    tinyasr_file_free(fobj);
    tinyasr_free(m);
    free(wav.samples);

    if (as_json) {
        fputs("{\"text\": \"", stdout);
        /* escapa el texto acumulado */
        for (size_t i = 0; i < acc_len; i++) {
            char c = acc[i];
            if (c == '"' || c == '\\') printf("\\%c", c);
            else if (c == '\n') printf("\\n");
            else if ((unsigned char)c < 0x20) printf("\\u%04x", c);
            else putchar(c);
        }
        fputs("\", \"lang\": \"", stdout);
        fputs(lang, stdout);
        printf("\", \"audio_seconds\": %.3f, \"load_seconds\": %.3f, \"infer_seconds\": %.3f, \"rtf\": %.4f}\n",
               wav.seconds, t_load, t_inf, wav.seconds > 0 ? t_inf / wav.seconds : 0.0);
    } else {
        printf("%s\n", acc);
    }
    fprintf(stderr, "tinyasr_cli: audio=%.1fs load=%.2fs infer=%.2fs rtf=%.3f lang=%s\n",
            wav.seconds, t_load, t_inf, wav.seconds > 0 ? t_inf / wav.seconds : 0.0, lang);
    free(acc);
    return 0;
}
