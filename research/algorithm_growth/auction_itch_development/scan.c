#include <CommonCrypto/CommonDigest.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

#define CHUNK (1024 * 1024)
#define MAX_CROSS 131072
#define MAX_BROKEN 131072

typedef struct { char symbol[9], category, authenticity, state, reason[5]; uint64_t state_ns; int seen; } Dir;
typedef struct { uint64_t ns, shares, match, state_ns; uint32_t price; uint16_t loc; char symbol[9], state, reason[5]; } Cross;
static Dir dirs[65536];
static Cross crosses[MAX_CROSS];
static uint64_t broken[MAX_BROKEN];
static size_t ncross, nbroken;
static uint64_t nmsg, ntype[256], nclose, decompressed;
static int ended, starts, end_events;

static void die(const char *s) { fprintf(stderr, "FAIL: %s\n", s); exit(1); }
static uint64_t be(const unsigned char *p, int n) { uint64_t v=0; while(n--) v=(v<<8)|*p++; return v; }
static void sym(char *out, const unsigned char *p, int n) {
    int i; for(i=0;i<n;i++) { if(p[i] < 32 || p[i] > 126 || p[i]=='"' || p[i]=='\\') die("unsafe ASCII"); out[i]=(char)p[i]; }
    while(i>0 && out[i-1]==' ') i--; out[i]=0;
}
static void time_str(uint64_t ns, char *out) {
    uint64_t s=ns/1000000000ULL, rem=ns%1000000000ULL;
    if(s>=86400) die("timestamp out of day");
    snprintf(out, 32, "%02llu:%02llu:%02llu.%09llu", s/3600, (s/60)%60, s%60, rem);
}

static void message(const unsigned char *p, unsigned len) {
    unsigned t=p[0]; nmsg++; ntype[t]++;
    if(ended) die("messages after end marker");
    if(t=='S') {
        if(len!=12) die("bad system event length");
        if(p[11]=='O') starts++;
        if(p[11]=='C') { ended=1; end_events++; }
    } else if(t=='R') {
        if(len!=39) die("bad directory length");
        uint16_t loc=(uint16_t)be(p+1,2); char name[9]; sym(name,p+11,8);
        if(dirs[loc].seen && (strcmp(name,dirs[loc].symbol) || dirs[loc].category!=(char)p[19])) die("conflicting directory entry");
        strcpy(dirs[loc].symbol,name); dirs[loc].category=(char)p[19]; dirs[loc].authenticity=(char)p[29]; dirs[loc].seen=1;
    } else if(t=='H') {
        if(len!=25) die("bad trading action length");
        uint16_t loc=(uint16_t)be(p+1,2); char name[9]; sym(name,p+11,8);
        if(dirs[loc].seen && strcmp(name,dirs[loc].symbol)) die("action mismatch");
        dirs[loc].state=(char)p[19]; dirs[loc].state_ns=be(p+5,6); sym(dirs[loc].reason,p+21,4);
    } else if(t=='Q') {
        if(len!=40) die("bad cross length");
        if(p[39]!='C') return;
        if(ncross>=MAX_CROSS) die("too many cross records");
        Cross *c=&crosses[ncross++]; c->loc=(uint16_t)be(p+1,2); c->ns=be(p+5,6);
        c->shares=be(p+11,8); sym(c->symbol,p+19,8); c->price=(uint32_t)be(p+27,4); c->match=be(p+31,8);
        c->state=dirs[c->loc].state; c->state_ns=dirs[c->loc].state_ns; strcpy(c->reason,dirs[c->loc].reason);
        nclose++;
    } else if(t=='B') {
        if(len!=19) die("bad trade break length");
        if(nbroken>=MAX_BROKEN) die("too many trade breaks");
        broken[nbroken++]=be(p+11,8);
    }
}
static int cmp64(const void *a,const void *b) { uint64_t x=*(const uint64_t*)a,y=*(const uint64_t*)b; return (x>y)-(x<y); }
static int isbroken(uint64_t id) { return bsearch(&id,broken,nbroken,sizeof(uint64_t),cmp64)!=NULL; }
static void hex(const unsigned char *p, size_t n, char *s) { static const char h[]="0123456789abcdef"; for(size_t i=0;i<n;i++){s[2*i]=h[p[i]>>4];s[2*i+1]=h[p[i]&15];}s[2*n]=0; }

int main(int argc,char **argv) {
    if(argc!=4) die("usage: scan gzip expected_compressed_bytes expected_sha256");
    uint64_t expected=strtoull(argv[2],NULL,10), total=0;
    FILE *f=fopen(argv[1],"rb"); if(!f) die("open archive");
    unsigned char *in=malloc(CHUNK), *out=malloc(CHUNK+65538); if(!in||!out) die("allocation");
    CC_MD5_CTX md5; CC_SHA256_CTX sha; CC_MD5_Init(&md5); CC_SHA256_Init(&sha);
    z_stream z={0}; if(inflateInit2(&z,15+16)!=Z_OK) die("gzip init");
    size_t carry=0; int done=0;
    while(!done) {
        size_t nr=fread(in,1,CHUNK,f); if(!nr) die("truncated gzip stream");
        total+=nr; CC_MD5_Update(&md5,in,(CC_LONG)nr); CC_SHA256_Update(&sha,in,(CC_LONG)nr);
        z.next_in=in; z.avail_in=(uInt)nr;
        while(z.avail_in>0) {
            z.next_out=out+carry; z.avail_out=CHUNK;
            int rc=inflate(&z,Z_NO_FLUSH); if(rc!=Z_OK && rc!=Z_STREAM_END) die("gzip integrity error");
            size_t size=carry+CHUNK-z.avail_out, pos=0; decompressed+=size-carry;
            while(size-pos>=2) {
                unsigned len=(out[pos]<<8)|out[pos+1];
                if(len==0 || len>1024) die("invalid message length prefix");
                if(size-pos<2+len) break;
                message(out+pos+2,len); pos+=2+len;
            }
            carry=size-pos; if(carry>65537) die("incomplete framing"); memmove(out,out+pos,carry);
            if(rc==Z_STREAM_END) { if(z.avail_in) die("bytes after gzip member"); done=1; break; }
        }
    }
    if(fgetc(f)!=EOF || ferror(f)) die("trailing compressed bytes or read error");
    fclose(f); inflateEnd(&z);
    if(total!=expected) die("compressed size mismatch");
    if(carry || starts!=1 || end_events!=1 || !ended) die("incomplete message stream");
    unsigned char md[CC_MD5_DIGEST_LENGTH], sh[CC_SHA256_DIGEST_LENGTH]; char mdh[33], shh[65];
    CC_MD5_Final(md,&md5); CC_SHA256_Final(sh,&sha); hex(md,sizeof(md),mdh); hex(sh,sizeof(sh),shh);
    if(strcmp(shh,argv[3])) die("SHA-256 mismatch against completed download receipt");
    qsort(broken,nbroken,sizeof(uint64_t),cmp64);
    uint64_t *ids=malloc(ncross*sizeof(uint64_t)); if(!ids && ncross) die("allocation");
    for(size_t i=0;i<ncross;i++) ids[i]=crosses[i].match;
    qsort(ids,ncross,sizeof(uint64_t),cmp64); for(size_t i=1;i<ncross;i++) if(ids[i]==ids[i-1]) die("duplicate cross match number"); free(ids);
    uint64_t canceled=0, zero=0, missing=0, notnasdaq=0, notlive=0, live=0, live_symbols=0;
    int seen[65536]={0}, target_count[4]={0}; const char *targets[]={"AAPL","MSFT","NVDA","AMZN"};
    for(size_t i=0;i<ncross;i++) {
        Cross *c=&crosses[i]; Dir *d=&dirs[c->loc];
        if(isbroken(c->match)) { canceled++; continue; }
        if(!d->seen) { missing++; continue; }
        if(strcmp(c->symbol,d->symbol)) die("cross/directory mismatch");
        if(d->category!='Q' && d->category!='G' && d->category!='S') { notnasdaq++; continue; }
        if(d->authenticity!='P') { notlive++; continue; }
        live++; if(!seen[c->loc]) { seen[c->loc]=1; live_symbols++; }
        if(!c->shares || !c->price) zero++;
        for(int k=0;k<4;k++) if(!strcmp(c->symbol,targets[k])) target_count[k]++;
    }
    printf("{\n  \"date\": \"2019-12-30\",\n  \"source\": \"https://emi.nasdaq.com/ITCH/Nasdaq%%20ITCH/12302019.NASDAQ_ITCH50.gz\",\n");
    printf("  \"archive_bytes\": %llu, \"archive_md5_unverified\": \"%s\", \"archive_sha256\": \"%s\", \"publisher_md5_http_status\": 404,\n",total,mdh,shh);
    printf("  \"framing\": {\"messages\": %llu, \"decompressed_bytes\": %llu, \"system_start_O\": %d, \"system_end_C\": %d, \"complete_gzip_crc_and_framing\": true},\n",nmsg,decompressed,starts,end_events);
    printf("  \"coverage\": {\"Q_all\": %llu, \"Q_closing_C\": %llu, \"B_all\": %llu, \"closing_matches_broken\": %llu, \"closing_missing_directory\": %llu, \"closing_not_nasdaq_listed\": %llu, \"closing_not_production\": %llu, \"nasdaq_listed_production_unbroken_closes\": %llu, \"nasdaq_listed_production_unbroken_symbols\": %llu, \"nasdaq_listed_production_unbroken_zero_price_or_volume\": %llu},\n",ntype['Q'],nclose,ntype['B'],canceled,missing,notnasdaq,notlive,live,live_symbols,zero);
    printf("  \"targets\": {\n");
    for(int k=0;k<4;k++) {
        printf("    \"%s\": [",targets[k]); int sep=0;
        for(size_t i=0;i<ncross;i++) {
            Cross *c=&crosses[i]; Dir *d=&dirs[c->loc]; if(strcmp(c->symbol,targets[k])) continue;
            char ts[32],hs[32]; time_str(c->ns,ts); if(c->state) time_str(c->state_ns,hs); else strcpy(hs,"");
            printf("%s{\"locate\": %u, \"market_category\": \"%c\", \"authenticity\": \"%c\", \"time_ns_since_midnight\": %llu, \"time_of_day\": \"%s\", \"price_raw_1e4\": %u, \"price_usd\": \"%u.%04u\", \"shares\": %llu, \"match_id\": \"%llu\", \"broken\": %s, \"trading_state_at_cross\": \"%c\", \"last_action_time\": \"%s\", \"last_action_reason\": \"%s\"}",sep?", ":"",c->loc,d->category?d->category:' ',d->authenticity?d->authenticity:' ',c->ns,ts,c->price,c->price/10000,c->price%10000,c->shares,c->match,isbroken(c->match)?"true":"false",c->state?c->state:' ',hs,c->reason); sep=1;
        }
        printf("]%s\n", k<3?",":"");
    }
    printf("  },\n  \"interpretation\": \"Nasdaq cross message, not evidence that any particular order filled; time is raw nanoseconds since midnight per ITCH 5 specification\"\n}\n");
    return 0;
}
