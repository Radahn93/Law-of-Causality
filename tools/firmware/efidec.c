// EFI 1.1 / Tiano standard decompressor (bounds-checked), written from the UEFI spec algorithm
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#define BITBUFSIZ 32
#define NC (0xff+256+2-3+1+0)
#define NC_ 510
#define CBIT 9
#define MAXPBIT 5
#define TBIT 5
#define NP 31
#define NT 19
#define NPT 31
typedef struct{const uint8_t*s;uint32_t in,insz;uint8_t*d;uint32_t out,outsz;uint16_t bc,blk;uint32_t bb,sb;uint16_t L[2*NC_-1],R[2*NC_-1];uint8_t cl[NC_],ptl[NPT];uint16_t ct[4096],ptt[256];int pbit,bad;}SD;
static void fill(SD*s,uint16_t n){s->bb=(uint32_t)((uint64_t)s->bb<<n);while(n>s->bc){n-=s->bc;s->bb|=(uint32_t)((uint64_t)s->sb<<n);if(s->in<s->insz){s->sb=s->s[s->in++];s->bc=8;}else{s->sb=0;s->bc=8;s->in++;if(s->in>s->insz+64){s->bad=1;}}}
 s->bc-=n;s->bb|=s->sb>>s->bc;}
static uint32_t gb(SD*s,uint16_t n){uint32_t o=n?s->bb>>(BITBUFSIZ-n):0;fill(s,n);return o;}
static int mk(SD*s,uint16_t nch,uint8_t*bl,uint16_t tb,uint16_t*t){uint16_t cnt[17]={0},w[17],st[18];for(int i=0;i<nch;i++){if(bl[i]>16)return 1;cnt[bl[i]]++;}
 st[0]=0;st[1]=0;for(int i=1;i<=16;i++)st[i+1]=(uint16_t)(st[i]+(cnt[i]<<(16-i)));if(st[17]!=0)return 1;
 uint16_t jb=16-tb;int i;w[0]=0;for(i=1;i<=tb;i++){st[i]>>=jb;w[i]=1u<<(tb-i);}for(;i<=16;i++)w[i]=1u<<(16-i);
 uint32_t k=st[tb+1]>>jb;uint32_t max=1u<<tb;if(k)while(k<max)t[k++]=0;uint16_t av=nch,mask=1u<<(15-tb);
 for(int c=0;c<nch;c++){int len=bl[c];if(!len||len>=17)continue;uint32_t nx=st[len]+w[len];if(len<=tb){if(st[len]>=nx||nx>max)return 1;for(uint32_t j=st[len];j<nx;j++)t[j]=c;}
  else{uint32_t k3=st[len];uint16_t*p=&t[k3>>jb];int n=len-tb;while(n--){if(*p==0&&av<2*NC_-1){s->R[av]=s->L[av]=0;*p=av++;}if(*p>=2*NC_-1)return 1;p=(k3&mask)?&s->R[*p]:&s->L[*p];k3<<=1;}*p=c;}
  st[len]=nx;}return 0;}
static uint32_t dp(SD*s){uint16_t v=s->ptt[s->bb>>24];if(v>=NP){uint32_t m=1u<<23;do{v=(s->bb&m)?s->R[v]:s->L[v];m>>=1;}while(v>=NP&&m);}
 fill(s,s->ptl[v]);uint32_t p=v;if(v>1)p=(1u<<(v-1))+gb(s,v-1);return p;}
static int rpt(SD*s,uint16_t nn,uint16_t nb,uint16_t sp){uint16_t n=gb(s,nb);if(!n){uint16_t c=gb(s,nb);for(int i=0;i<256;i++)s->ptt[i]=c;memset(s->ptl,0,nn);return 0;}
 uint16_t i=0;while(i<n&&i<NPT){uint16_t c=s->bb>>29;if(c==7){uint32_t m=1u<<28;while(m&s->bb){m>>=1;c++;}}fill(s,c<7?3:c-3);s->ptl[i++]=c;if(i==sp){int z=gb(s,2);while(z-->0&&i<NPT)s->ptl[i++]=0;}}
 while(i<nn&&i<NPT)s->ptl[i++]=0;return mk(s,nn,s->ptl,8,s->ptt);}
static void rcl(SD*s){uint16_t n=gb(s,CBIT);if(!n){uint16_t c=gb(s,CBIT);memset(s->cl,0,NC_);for(int i=0;i<4096;i++)s->ct[i]=c;return;}
 uint16_t i=0;while(i<n&&i<NC_){uint16_t c=s->ptt[s->bb>>24];if(c>=NT){uint32_t m=1u<<23;do{c=(m&s->bb)?s->R[c]:s->L[c];m>>=1;}while(c>=NT&&m);}
  fill(s,s->ptl[c]);if(c<=2){int k=c==0?1:c==1?gb(s,4)+3:gb(s,CBIT)+20;while(k-->0&&i<NC_)s->cl[i++]=0;}else s->cl[i++]=c-2;}
 while(i<NC_)s->cl[i++]=0;if(mk(s,NC_,s->cl,12,s->ct))s->bad=1;}
static uint16_t dc(SD*s){if(!s->blk){s->blk=gb(s,16);if(rpt(s,NT,TBIT,3)){s->bad=1;return 0;}rcl(s);if(rpt(s,NP,s->pbit,0xffff)){s->bad=1;return 0;}}
 s->blk--;uint16_t j=s->ct[s->bb>>20];if(j>=NC_){uint32_t m=1u<<19;do{j=(s->bb&m)?s->R[j]:s->L[j];m>>=1;}while(j>=NC_&&m);}fill(s,s->cl[j]);return j;}
static int run(const uint8_t*b,uint32_t n,int pb,uint8_t**o,uint32_t*on){if(n<8)return 1;uint32_t cs=*(uint32_t*)b,os=*(uint32_t*)(b+4);if(os>(64u<<20)||cs+8>n+16)return 1;
 SD*s=calloc(1,sizeof*s);s->s=b+8;s->insz=cs<n-8?cs:n-8;s->d=malloc(os+300);s->outsz=os;s->pbit=pb;fill(s,BITBUFSIZ);
 while(s->out<os&&!s->bad){uint16_t c=dc(s);if(s->bad)break;if(c<256)s->d[s->out++]=c;else{uint32_t l=c-256+3;uint32_t p=dp(s);if(p+1>s->out){s->bad=1;break;}uint32_t q=s->out-p-1;while(l--&&s->out<os)s->d[s->out++]=s->d[q++];}}
 *o=s->d;*on=s->out;int r=s->bad||s->out!=os;free(s);return r;}
int main(int a,char**v){FILE*f=fopen(v[1],"rb");fseek(f,0,2);long n=ftell(f);rewind(f);uint8_t*b=malloc(n+16);fread(b,1,n,f);fclose(f);
 long off=a>3?atol(v[3]):0;for(int pb=4;pb<=5;pb++){uint8_t*o;uint32_t on;if(!run(b+off,n-off,pb,&o,&on)){f=fopen(v[2],"wb");fwrite(o,1,on,f);fclose(f);printf("ok pbit=%d size=%u\n",pb,on);return 0;}}
 puts("fail");return 1;}
