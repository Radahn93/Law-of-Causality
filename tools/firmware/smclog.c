// read-only AppleSMC key reader (selector 2: 9=info 5=read)
#include <IOKit/IOKitLib.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
typedef struct {char a,b,c,r;UInt16 rel;} V; typedef struct{UInt16 v,l;UInt32 c,g,m;} P;
typedef struct{UInt32 size,type;char attr;} I;
typedef struct{UInt32 key;V v;P p;I i;char result,status,data8;UInt32 data32;unsigned char bytes[32];} D;
static io_connect_t c;
static UInt32 k4(const char*s){return (s[0]<<24)|(s[1]<<16)|(s[2]<<8)|s[3];}
static int rd(const char*k,D*o){D in={0},out={0};size_t n=sizeof(D);in.key=k4(k);in.data8=9;
 if(IOConnectCallStructMethod(c,2,&in,sizeof in,&out,&n)||out.result)return out.result?(unsigned char)out.result:-1;
 I inf=out.i;in.i.size=inf.size;in.data8=5;n=sizeof(D);memset(&out,0,sizeof out);
 if(IOConnectCallStructMethod(c,2,&in,sizeof in,&out,&n)||out.result)return (unsigned char)out.result;
 out.i=inf;*o=out;return 0;}
int main(int ac,char**av){io_service_t s=IOServiceGetMatchingService(0,IOServiceMatching("AppleSMC"));
 if(!s||IOServiceOpen(s,mach_task_self(),0,&c)){puts("open fail");return 1;}
 const char*ks[]={"FNum","F0Ac","F0Mn","F0Mx","F0Tg","F0Md","F0Sf","FS! ","F0ID","TC0P","TC0C","TC0D","TCXC","TP0P","TM0P","TH0P","VR3R","V50R","VM0R","PCPT","PC0C"};
 for(unsigned i=0;i<sizeof ks/sizeof*ks;i++){D o;int r=rd(ks[i],&o);if(r){printf("%s  err 0x%02x\n",ks[i],r);continue;}
  UInt32 t=o.i.type;printf("%s  type=%c%c%c%c size=%u attr=0x%02x raw=",ks[i],t>>24,t>>16,t>>8,t,o.i.size,(unsigned char)o.i.attr);
  for(unsigned j=0;j<o.i.size&&j<32;j++)printf("%02x",o.bytes[j]);
  if(t==k4("fpe2"))printf("  = %.0f",((o.bytes[0]<<8)|o.bytes[1])/4.0);
  if(t==k4("sp78"))printf("  = %.1f",(signed char)o.bytes[0]+o.bytes[1]/256.0);
  if(t==k4("flt ")){float f;memcpy(&f,o.bytes,4);printf("  = %.2f",f);}puts("");}
 if(ac>1){for(int i=0;i<atoi(av[1]);i++){D a,b,c2;rd("F0Ac",&a);rd("TC0P",&b);rd("TM0P",&c2);printf("%d,%.0f,%.1f,%.1f\n",i,((a.bytes[0]<<8)|a.bytes[1])/4.0,(signed char)b.bytes[0]+b.bytes[1]/256.0,(signed char)c2.bytes[0]+c2.bytes[1]/256.0);fflush(stdout);sleep(1);}}
 return 0;}
