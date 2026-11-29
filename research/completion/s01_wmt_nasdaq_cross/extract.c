#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>
#define CHUNK (4u*1024u*1024u)
#define EXTRA 65537u
static uint64_t be(const unsigned char *p, int n) { uint64_t x=0; while(n--) x=(x<<8)|*p++; return x; }
static void sym(const unsigned char *p) { for (int i=0;i<8;i++) printf("%02x",p[i]); }
int main(int argc, char **argv) {
    if(argc!=2) { fprintf(stderr,"usage: extract file.gz\n"); return 2; }
    FILE *f=fopen(argv[1],"rb"); if(!f) { perror("open"); return 1; }
    unsigned char magic[2]; int ok=fread(magic,1,2,f)==2 && magic[0]==0x1f && magic[1]==0x8b; fclose(f);
    if(!ok) { fprintf(stderr,"not gzip\n"); return 1; }
    gzFile z=gzopen(argv[1],"rb"); if(!z) return 1; gzbuffer(z,1024*1024);
    unsigned char *buf=malloc(CHUNK+EXTRA); if(!buf) return 1;
    size_t available=0; uint64_t records=0,bytes=0,qall=0,qclose=0,broken=0; unsigned starts=0,ends=0; int last_sc=0,failed=0,done=0;
    while(!done && !failed) {
        int n=gzread(z,buf+available,CHUNK);
        if(n<0) { fprintf(stderr,"gzip read: %s\n",gzerror(z,NULL)); failed=1; break; }
        if(!n) { int e; const char *message=gzerror(z,&e); if(e!=Z_OK && e!=Z_STREAM_END) { fprintf(stderr,"gzip eof: %s\n",message); failed=1; } done=1; }
        available+=(size_t)n; bytes+=(uint64_t)n; size_t pos=0;
        while(available-pos>=2) {
            unsigned len=((unsigned)buf[pos]<<8)|buf[pos+1];
            if(!len) { fprintf(stderr,"zero record length\n"); failed=1; break; }
            if(available-pos<len+2u) break;
            const unsigned char *p=buf+pos+2; unsigned char type=p[0]; records++;
            if((type=='S' && len!=12)||(type=='R' && len!=39)||(type=='H' && len!=25)||(type=='Q' && len!=40)||(type=='B' && len!=19)) { fprintf(stderr,"invalid %c length %u at %" PRIu64 "\n",type,len,records); failed=1; break; }
            last_sc=type=='S' && p[11]=='C';
            if(type=='S' && p[11]=='O') starts++;
            if(last_sc) ends++;
            if(type=='R') { printf("R,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",",records,be(p+1,2),be(p+5,6)); sym(p+11); printf(",%u,%u\n",p[19],p[29]); }
            else if(type=='H' && !memcmp(p+11,"WMT     ",8)) { printf("H,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",",records,be(p+1,2),be(p+5,6)); sym(p+11); printf(",%u,",p[19]); for(int j=21;j<25;j++) printf("%02x",p[j]); putchar('\n'); }
            else if(type=='Q') { qall++; if(p[39]=='C') { qclose++; printf("Q,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",",records,be(p+1,2),be(p+5,6)); sym(p+19); printf(",%" PRIu64 ",%" PRIu64 ",%" PRIu64 "\n",be(p+11,8),be(p+27,4),be(p+31,8)); } }
            else if(type=='B') { broken++; printf("B,%" PRIu64 ",%" PRIu64 "\n",records,be(p+11,8)); }
            pos+=len+2u;
        }
        available-=pos; memmove(buf,buf+pos,available);
    }
    if(available && !failed) { fprintf(stderr,"truncated record\n"); failed=1; }
    if(gzclose(z)!=Z_OK) { fprintf(stderr,"gzip close failed\n"); failed=1; }
    if(!last_sc || starts!=1 || ends!=1) { fprintf(stderr,"system event framing failed\n"); failed=1; }
    if(!failed) printf("M,%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%u,%u\n",records,bytes,qall,qclose,broken,starts,ends);
    free(buf); return failed?1:0;
}
