#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

#define CHUNK (4u * 1024u * 1024u)
#define EXTRA 65537u

typedef struct { int symbol; uint64_t ns, shares, match; uint32_t price; int broken; } Cross;
static const char *symbols[] = {"AAPL    ", "MSFT    ", "NVDA    ", "AMZN    "};
static uint64_t number(const unsigned char *p, int n) {
    uint64_t x = 0;
    while (n--) x = (x << 8) | *p++;
    return x;
}
static void *grow(void *p, size_t *cap, size_t size) {
    size_t next = *cap ? *cap * 2 : 32;
    if (next < *cap || next > SIZE_MAX / size) { fprintf(stderr, "size overflow\n"); exit(1); }
    void *q = realloc(p, next * size);
    if (!q) { fprintf(stderr, "out of memory\n"); exit(1); }
    *cap = next;
    return q;
}
static int cmp64(const void *a, const void *b) {
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}
int main(int argc, char **argv) {
    if (argc != 2) { fprintf(stderr, "usage: %s input.gz\n", argv[0]); return 2; }
    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror(argv[1]); return 1; }
    unsigned char magic[2];
    int is_gzip = fread(magic, 1, 2, f) == 2 && magic[0] == 0x1f && magic[1] == 0x8b;
    fclose(f);
    if (!is_gzip) { fprintf(stderr, "input is not gzip\n"); return 1; }
    gzFile z = gzopen(argv[1], "rb");
    if (!z) { fprintf(stderr, "cannot open gzip\n"); return 1; }
    gzbuffer(z, 1024 * 1024);
    unsigned char *buf = malloc(CHUNK + EXTRA);
    if (!buf) { fprintf(stderr, "out of memory\n"); gzclose(z); return 1; }
    Cross *xs = NULL; uint64_t *breaks = NULL;
    size_t nx = 0, cx = 0, nb = 0, cb = 0, available = 0;
    uint64_t records = 0, bytes = 0, end_count = 0;
    int last_sc = 0, failed = 0, done = 0;
    while (!done && !failed) {
        int n = gzread(z, buf + available, CHUNK);
        if (n < 0) { int err; const char *m = gzerror(z, &err); fprintf(stderr, "gzip read error: %s\n", m); failed = 1; break; }
        if (n == 0) {
            int err; const char *m = gzerror(z, &err);
            if (err != Z_OK && err != Z_STREAM_END) { fprintf(stderr, "gzip error: %s\n", m); failed = 1; }
            done = 1;
        }
        available += (size_t)n; bytes += (uint64_t)n;
        size_t pos = 0;
        while (available - pos >= 2) {
            unsigned len = ((unsigned)buf[pos] << 8) | buf[pos + 1];
            if (!len) { fprintf(stderr, "zero-length record at # %" PRIu64 "\n", records + 1); failed = 1; break; }
            if (available - pos < len + 2u) break;
            const unsigned char *p = buf + pos + 2;
            ++records;
            last_sc = len == 12 && p[0] == 'S' && p[11] == 'C';
            if (last_sc) ++end_count;
            if (p[0] == 'S' && len != 12) { fprintf(stderr, "invalid S length\n"); failed = 1; break; }
            if (p[0] == 'Q') {
                if (len != 40) { fprintf(stderr, "invalid Q length\n"); failed = 1; break; }
                if (p[39] == 'C') for (int k = 0; k < 4; ++k) if (!memcmp(p + 19, symbols[k], 8)) {
                    if (nx == cx) xs = grow(xs, &cx, sizeof(*xs));
                    xs[nx++] = (Cross){k, number(p + 5, 6), number(p + 11, 8), number(p + 31, 8), (uint32_t)number(p + 27, 4), 0};
                    break;
                }
            } else if (p[0] == 'B') {
                if (len != 19) { fprintf(stderr, "invalid B length\n"); failed = 1; break; }
                if (nb == cb) breaks = grow(breaks, &cb, sizeof(*breaks));
                breaks[nb++] = number(p + 11, 8);
            }
            pos += 2u + len;
        }
        available -= pos;
        memmove(buf, buf + pos, available);
    }
    if (available && !failed) { fprintf(stderr, "incomplete final record (%zu bytes)\n", available); failed = 1; }
    if (gzclose(z) != Z_OK) { fprintf(stderr, "gzip close error\n"); failed = 1; }
    if (!failed && !last_sc) { fprintf(stderr, "last record is not S/C\n"); failed = 1; }
    if (!failed) {
        if (nb) qsort(breaks, nb, sizeof(*breaks), cmp64);
        for (size_t i = 0; i < nx; ++i) xs[i].broken = nb && bsearch(&xs[i].match, breaks, nb, sizeof(*breaks), cmp64) != NULL;
        printf("{\"records\":%" PRIu64 ",\"uncompressed_bytes\":%" PRIu64 ",\"last_record_sc\":true,\"sc_count\":%" PRIu64 ",\"b_count\":%zu,\"crosses\":[", records, bytes, end_count, nb);
        for (size_t i = 0; i < nx; ++i) {
            Cross *x = &xs[i];
            printf("%s{\"symbol\":\"%.4s\",\"price_raw\":%" PRIu32 ",\"shares\":%" PRIu64 ",\"time_ns\":%" PRIu64 ",\"match_id\":\"%" PRIu64 "\",\"broken\":%s}", i ? "," : "", symbols[x->symbol], x->price, x->shares, x->ns, x->match, x->broken ? "true" : "false");
        }
        puts("]}");
    }
    free(xs); free(breaks); free(buf);
    return failed ? 1 : 0;
}
