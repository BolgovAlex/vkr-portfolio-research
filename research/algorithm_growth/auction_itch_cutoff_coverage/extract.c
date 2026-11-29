#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

#define CHUNK (4u * 1024u * 1024u)
#define EXTRA 65537u
#define NS 1000000000ULL
#define NLOC 65536
#define NCUT 6

typedef struct { uint64_t time, paired, imbalance; uint32_t reference; unsigned char side, present; } I;
typedef struct {
    unsigned char seen, category, authenticity, symbol[8];
    I cuts[NCUT], last, previous;
    uint64_t ties, ties_before_group;
} Stock;
typedef struct {
    unsigned loc; unsigned char symbol[8]; uint64_t time, shares, match, ties; uint32_t price;
    I cuts[NCUT + 1];
} Cross;
static Stock stocks[NLOC];
static const uint64_t cut[NCUT] = {57300ULL*NS, 57450ULL*NS, 57475ULL*NS, 57479ULL*NS, 57480ULL*NS, 57595ULL*NS};
static uint64_t be(const unsigned char *p, int n) { uint64_t x=0; while (n--) x=(x<<8)|*p++; return x; }
static void *expand(void *p, size_t *capacity, size_t width) {
    size_t cap=*capacity?*capacity*2:1024;
    if (cap<*capacity || cap>SIZE_MAX/width) { fprintf(stderr,"allocation overflow\n"); exit(1); }
    void *q=realloc(p,cap*width); if (!q) { fprintf(stderr,"allocation failed\n"); exit(1); }
    *capacity=cap; return q;
}
static int cmp64(const void *a,const void *b) {
    uint64_t x=*(const uint64_t*)a,y=*(const uint64_t*)b; return (x>y)-(x<y);
}
static int eligible(I i,int k) { return i.present && (k==4 ? i.time<cut[k] : i.time<=cut[k]); }
static void out_i(I i) {
    if (!i.present) { fputs(",,,,,",stdout); return; }
    printf(",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%u,%" PRIu32, i.time,i.paired,i.imbalance,i.side,i.reference);
}
int main(int argc,char **argv) {
    if (argc!=2) { fprintf(stderr,"usage: %s input.gz\n",argv[0]); return 2; }
    FILE *f=fopen(argv[1],"rb"); if (!f) { perror("input"); return 1; }
    unsigned char magic[2]; int ok=fread(magic,1,2,f)==2 && magic[0]==0x1f && magic[1]==0x8b; fclose(f);
    if (!ok) { fprintf(stderr,"not gzip\n"); return 1; }
    gzFile z=gzopen(argv[1],"rb"); if (!z) return 1; gzbuffer(z,1024*1024);
    unsigned char *buf=malloc(CHUNK+EXTRA); if (!buf) return 1;
    Cross *crosses=NULL; uint64_t *broken=NULL; size_t nc=0,cc=0,nb=0,cb=0,available=0;
    uint64_t records=0,bytes=0,qall=0,qclose=0; unsigned starts=0,ends=0; int last_sc=0,failed=0,done=0;
    while (!done && !failed) {
        int n=gzread(z,buf+available,CHUNK);
        if (n<0) { fprintf(stderr,"gzip read: %s\n",gzerror(z,NULL)); failed=1; break; }
        if (!n) { int e; const char *msg=gzerror(z,&e); if (e!=Z_OK && e!=Z_STREAM_END) { fprintf(stderr,"gzip eof: %s\n",msg); failed=1; } done=1; }
        available+=(size_t)n; bytes+=(uint64_t)n; size_t pos=0;
        while (available-pos>=2) {
            unsigned len=((unsigned)buf[pos]<<8)|buf[pos+1];
            if (!len) { fprintf(stderr,"zero record length at %" PRIu64 "\n",records+1); failed=1; break; }
            if (available-pos<len+2u) break;
            const unsigned char *p=buf+pos+2; unsigned char type=p[0]; records++;
            if ((type=='S' && len!=12) || (type=='R' && len!=39) || (type=='H' && len!=25) || (type=='I' && len!=50) || (type=='Q' && len!=40) || (type=='B' && len!=19)) { fprintf(stderr,"invalid %c length %u at %" PRIu64 "\n",type,len,records); failed=1; break; }
            last_sc=type=='S' && p[11]=='C';
            if (type=='S' && p[11]=='O') starts++;
            if (last_sc) ends++;
            if (type=='R') {
                unsigned loc=(unsigned)be(p+1,2); Stock *s=&stocks[loc];
                if (s->seen && (memcmp(s->symbol,p+11,8) || s->category!=p[19] || s->authenticity!=p[29])) { fprintf(stderr,"conflicting directory at %" PRIu64 "\n",records); failed=1; break; }
                s->seen=1; memcpy(s->symbol,p+11,8); s->category=p[19]; s->authenticity=p[29];
            } else if (type=='H') {
                unsigned loc=(unsigned)be(p+1,2); Stock *s=&stocks[loc];
                if (s->seen && memcmp(s->symbol,p+11,8)) { fprintf(stderr,"H symbol mismatch at %" PRIu64 "\n",records); failed=1; break; }
            } else if (type=='I' && p[48]=='C') {
                unsigned loc=(unsigned)be(p+1,2); Stock *s=&stocks[loc];
                if (!s->seen || memcmp(s->symbol,p+28,8) || !strchr("BSNO",p[27])) { fprintf(stderr,"I directory or direction mismatch at %" PRIu64 "\n",records); failed=1; break; }
                I i={.time=be(p+5,6),.paired=be(p+11,8),.imbalance=be(p+19,8),.reference=(uint32_t)be(p+44,4),.side=p[27],.present=1};
                if (s->last.present && i.time<s->last.time) { fprintf(stderr,"nonmonotone I at %" PRIu64 "\n",records); failed=1; break; }
                if (s->last.present && i.time==s->last.time) s->ties++;
                else { s->previous=s->last; s->ties_before_group=s->ties; }
                s->last=i;
                for (int k=0;k<NCUT;k++) if (eligible(i,k)) s->cuts[k]=i;
            } else if (type=='Q') {
                qall++;
                if (p[39]=='C') {
                    qclose++; unsigned loc=(unsigned)be(p+1,2); Stock *s=&stocks[loc]; uint64_t ts=be(p+5,6);
                    if (s->seen && memcmp(s->symbol,p+19,8)) { fprintf(stderr,"Q symbol mismatch at %" PRIu64 "\n",records); failed=1; break; }
                    if (s->last.present && s->last.time>ts) { fprintf(stderr,"Q timestamp precedes seen I at %" PRIu64 "\n",records); failed=1; break; }
                    if (nc==cc) crosses=expand(crosses,&cc,sizeof(*crosses));
                    Cross *q=&crosses[nc++]; memset(q,0,sizeof(*q)); q->loc=loc; memcpy(q->symbol,p+19,8);
                    q->time=ts; q->shares=be(p+11,8); q->price=(uint32_t)be(p+27,4); q->match=be(p+31,8);
                    q->ties=s->last.present && s->last.time==ts ? s->ties_before_group : s->ties;
                    for (int k=0;k<NCUT;k++) {
                        I i=s->cuts[k]; if (i.present && i.time>=ts) i=s->previous;
                        if (i.present && i.time<ts && eligible(i,k)) q->cuts[k]=i;
                    }
                    I last=s->last; if (last.present && last.time>=ts) last=s->previous;
                    if (last.present && last.time<ts) q->cuts[NCUT]=last;
                }
            } else if (type=='B') {
                if (nb==cb) broken=expand(broken,&cb,sizeof(*broken)); broken[nb++]=be(p+11,8);
            }
            pos+=len+2u;
        }
        available-=pos; memmove(buf,buf+pos,available);
    }
    if (available && !failed) { fprintf(stderr,"truncated record\n"); failed=1; }
    if (gzclose(z)!=Z_OK) { fprintf(stderr,"gzip close failed\n"); failed=1; }
    if (!last_sc || starts!=1 || ends!=1) { fprintf(stderr,"system event framing failed\n"); failed=1; }
    if (!failed) {
        if (nb) qsort(broken,nb,sizeof(*broken),cmp64);
        printf("M,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%zu,%u,%u\n",records,bytes,qall,qclose,nb,starts,ends);
        for (size_t j=0;j<nc;j++) {
            Cross *q=&crosses[j]; Stock *s=&stocks[q->loc];
            int isbroken=nb && bsearch(&q->match,broken,nb,sizeof(*broken),cmp64)!=NULL;
            printf("Q,%u,",q->loc); for (int k=0;k<8;k++) printf("%02x",q->symbol[k]);
            printf(",%u,%u,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu32 ",%" PRIu64 ",%d,%" PRIu64, s->seen,s->category,s->authenticity,q->time,q->shares,q->price,q->match,isbroken,q->ties);
            for (int k=0;k<NCUT+1;k++) out_i(q->cuts[k]);
            fputc('\n',stdout);
        }
    }
    free(buf); free(crosses); free(broken); return failed?1:0;
}
