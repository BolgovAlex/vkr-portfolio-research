#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

#define CHUNK (4u * 1024u * 1024u)
#define EXTRA 65537u
#define NS 1000000000ULL

typedef struct { uint64_t ts, paired, imbalance; uint32_t reference; char side; int present; unsigned char raw[50]; } Imbalance;
typedef struct { uint64_t ts, shares, match; uint32_t price; unsigned locate; int present; } Cross;
typedef struct { unsigned locate, mappings; uint64_t count, previous; int saw_q; Imbalance at55, at5955, last; Cross cross; Imbalance *items; size_t capacity; } State;
static const char *symbols[] = {"AAPL    ", "MSFT    ", "NVDA    ", "AMZN    "};
static uint64_t number(const unsigned char *p, int n) {
    uint64_t x = 0;
    while (n--) x = (x << 8) | *p++;
    return x;
}
static void print_i(Imbalance i) {
    if (!i.present) { fputs("null", stdout); return; }
    printf("{\"time_ns\":%" PRIu64 ",\"paired_shares\":%" PRIu64 ",\"imbalance_shares\":%" PRIu64 ",\"direction\":\"%c\",\"reference_price_raw_1e4\":%" PRIu32 ",\"raw_hex\":\"", i.ts, i.paired, i.imbalance, i.side, i.reference);
    for (size_t j=0;j<sizeof(i.raw);j++) printf("%02x",i.raw[j]);
    fputs("\"}",stdout);
}
int main(int argc, char **argv) {
    if (argc != 6) { fprintf(stderr, "usage: %s archive.gz Q1 Q2 Q3 Q4\n", argv[0]); return 2; }
    uint64_t expected[4]; State st[4] = {0};
    for (int k = 0; k < 4; k++) { char *end; expected[k] = strtoull(argv[k+2], &end, 10); if (*end || !expected[k]) return 2; }
    FILE *f = fopen(argv[1], "rb"); if (!f) { perror("input"); return 1; }
    unsigned char magic[2]; int valid = fread(magic, 1, 2, f) == 2 && magic[0] == 0x1f && magic[1] == 0x8b; fclose(f);
    if (!valid) { fprintf(stderr, "not gzip\n"); return 1; }
    gzFile z = gzopen(argv[1], "rb"); if (!z) return 1;
    gzbuffer(z, 1024 * 1024);
    unsigned char *buf = malloc(CHUNK + EXTRA); if (!buf) return 1;
    size_t available = 0; uint64_t records = 0, bytes = 0; int last_sc = 0, sc_count = 0, failed = 0, done = 0;
    while (!done && !failed) {
        int n = gzread(z, buf + available, CHUNK);
        if (n < 0) { fprintf(stderr, "gzip read failed: %s\n", gzerror(z, NULL)); failed = 1; break; }
        if (n == 0) { int e; const char *msg = gzerror(z, &e); if (e != Z_OK && e != Z_STREAM_END) { fprintf(stderr, "gzip end failed: %s\n", msg); failed = 1; } done = 1; }
        available += (size_t)n; bytes += (uint64_t)n;
        size_t pos = 0;
        while (available - pos >= 2) {
            unsigned len = ((unsigned)buf[pos] << 8) | buf[pos+1];
            if (!len) { fprintf(stderr, "zero length at record %" PRIu64 "\n", records+1); failed = 1; break; }
            if (available - pos < len + 2u) break;
            const unsigned char *p = buf + pos + 2;
            records++;
            if ((p[0]=='S' && len!=12) || (p[0]=='R' && len!=39) || (p[0]=='Q' && len!=40) || (p[0]=='I' && len!=50)) { fprintf(stderr, "invalid type %c length %u at %" PRIu64 "\n", p[0], len, records); failed=1; break; }
            last_sc = len==12 && p[0]=='S' && p[11]=='C'; if (last_sc) sc_count++;
            if (p[0]=='R') for (int k=0;k<4;k++) if (!memcmp(p+11,symbols[k],8)) { st[k].locate=(unsigned)number(p+1,2); st[k].mappings++; }
            if (p[0]=='I' && p[48]=='C') for (int k=0;k<4;k++) {
                int sym = !memcmp(p+28,symbols[k],8), loc = st[k].mappings && number(p+1,2)==st[k].locate;
                if (sym != loc) { fprintf(stderr,"I symbol/locate mismatch at %" PRIu64 "\n",records); failed=1; break; }
                if (!sym) continue;
                if (st[k].mappings!=1 || !strchr("BSNO",p[27])) { fprintf(stderr,"invalid I mapping or direction\n"); failed=1; break; }
                uint64_t ts=number(p+5,6);
                if (st[k].previous && ts<st[k].previous) { fprintf(stderr,"nonmonotone I for %.4s\n",symbols[k]); failed=1; break; }
                st[k].previous=ts;
                if (ts < expected[k]) {
                    if (st[k].saw_q) { fprintf(stderr,"I before Q timestamp appears after Q\n"); failed=1; break; }
                    Imbalance i={.ts=ts,.paired=number(p+11,8),.imbalance=number(p+19,8),.reference=(uint32_t)number(p+44,4),.side=(char)p[27],.present=1};
                    memcpy(i.raw,p,50);
                    if (st[k].count == st[k].capacity) {
                        size_t cap = st[k].capacity ? st[k].capacity * 2 : 512;
                        if (cap < st[k].capacity || cap > SIZE_MAX / sizeof(i)) { fprintf(stderr, "NOII buffer overflow\n"); failed=1; break; }
                        Imbalance *items = realloc(st[k].items, cap * sizeof(i));
                        if (!items) { fprintf(stderr, "NOII allocation failed\n"); failed=1; break; }
                        st[k].items=items; st[k].capacity=cap;
                    }
                    st[k].items[st[k].count++] = i; st[k].last=i;
                    if (ts <= (15*3600ULL+55*60ULL)*NS) st[k].at55=i;
                    if (ts <= (15*3600ULL+59*60ULL+55ULL)*NS) st[k].at5955=i;
                }
            }
            if (p[0]=='Q' && p[39]=='C') for (int k=0;k<4;k++) {
                int sym=!memcmp(p+19,symbols[k],8), loc=st[k].mappings && number(p+1,2)==st[k].locate;
                if (sym != loc) { fprintf(stderr,"Q symbol/locate mismatch at %" PRIu64 "\n",records); failed=1; break; }
                if (!sym) continue;
                if (st[k].saw_q || st[k].mappings!=1) { fprintf(stderr,"duplicate Q or mapping\n"); failed=1; break; }
                st[k].saw_q=1;
                st[k].cross=(Cross){number(p+5,6),number(p+11,8),number(p+31,8),(uint32_t)number(p+27,4),(unsigned)number(p+1,2),1};
            }
            if (failed) break;
            pos += len+2u;
        }
        available -= pos; memmove(buf,buf+pos,available);
    }
    if (available && !failed) { fprintf(stderr,"incomplete final frame\n"); failed=1; }
    if (gzclose(z)!=Z_OK) { fprintf(stderr,"gzip close failed\n"); failed=1; }
    if (!last_sc || sc_count!=1) { fprintf(stderr,"missing/duplicate final S/C\n"); failed=1; }
    for (int k=0;k<4;k++) if (st[k].mappings!=1 || !st[k].saw_q || st[k].cross.ts!=expected[k]) { fprintf(stderr,"missing or inconsistent Q for %.4s\n",symbols[k]); failed=1; }
    if (!failed) {
        printf("{\"records\":%" PRIu64 ",\"uncompressed_bytes\":%" PRIu64 ",\"complete_gzip_crc_and_framing\":true,\"final_sc_count\":%d,\"symbols\":[",records,bytes,sc_count);
        for (int k=0;k<4;k++) {
            Cross q=st[k].cross;
            printf("%s{\"symbol\":\"%.4s\",\"locate\":%u,\"count_i_before_q\":%" PRIu64 ",\"q\":{\"time_ns\":%" PRIu64 ",\"shares\":%" PRIu64 ",\"price_raw_1e4\":%" PRIu32 ",\"match_id\":\"%" PRIu64 "\"},\"at_1555\":",k?",":"",symbols[k],q.locate,st[k].count,q.ts,q.shares,q.price,q.match);
            print_i(st[k].at55); fputs(",\"at_155955\":",stdout); print_i(st[k].at5955); fputs(",\"last_before_q\":",stdout); print_i(st[k].last); fputs(",\"events\":[",stdout); for (uint64_t j=0;j<st[k].count;j++) { if (j) fputc(',',stdout); print_i(st[k].items[j]); } fputs("]}",stdout);
        }
        puts("]}");
    }
    for (int k=0;k<4;k++) free(st[k].items);
    free(buf); return failed?1:0;
}
