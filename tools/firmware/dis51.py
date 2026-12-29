import sys
d=open(sys.argv[1],'rb').read()
SFR={0x81:'SP',0x82:'DPL',0x83:'DPH',0xD0:'PSW',0xE0:'A',0xF0:'B',0xA8:'IE',0x80:'P0',0x90:'P1',0xA0:'P2',0xB0:'P3'}
def dr(x): return SFR.get(x,f"{x:02x}h")
def bt(x): 
    if x>=0x80: return f"{dr(x&0xf8)}.{x&7}"
    return f"{0x20+(x>>3):02x}h.{x&7}"
def one(p):
    o=d[p]; b=lambda i:d[p+i] if p+i<len(d) else 0
    rel=lambda n:(p+n+(b(n-1)-256 if b(n-1)>127 else b(n-1)))
    lo=o&0xf; hi=o>>4
    if lo==1:
        t=((p+2)&~0x7ff)|((o>>5)<<8)|b(1); return 2,("ACALL" if hi&1 else "AJMP")+f" {t:04x}"
    r=(f"R{lo-8}" if lo>=8 else f"@R{lo-6}" if lo>=6 else None)
    if r:
        n={0:"INC",1:"DEC",2:"ADD A,",3:"ADDC A,",4:"ORL A,",5:"ANL A,",6:"XRL A,",9:"SUBB A,",0xC:"XCH A,",0xE:"MOV A,"}
        if hi in n: return 1,n[hi]+(" " if hi<2 else "")+r
        if hi==7: return 2,f"MOV {r},#{b(1):02x}"
        if hi==8: return 2,f"MOV {dr(b(1))},{r}"
        if hi==0xA: return 2,f"MOV {r},{dr(b(1))}"
        if hi==0xB: return 3,f"CJNE {r},#{b(1):02x},{rel(3):04x}"
        if hi==0xD: return (2,f"DJNZ {r},{rel(2):04x}") if lo>=8 else (1,f"XCHD A,{r}")
        if hi==0xF: return 1,f"MOV {r},A"
    if lo==5:
        n={0:"INC",1:"DEC",2:"ADD A,",3:"ADDC A,",4:"ORL A,",5:"ANL A,",6:"XRL A,",9:"SUBB A,",0xC:"XCH A,",0xE:"MOV A,"}
        if hi in n: return 2,n[hi]+(" " if hi<2 else "")+dr(b(1))
        if hi==7: return 3,f"MOV {dr(b(1))},#{b(2):02x}"
        if hi==8: return 3,f"MOV {dr(b(2))},{dr(b(1))}"
        if hi==0xB: return 3,f"CJNE A,{dr(b(1))},{rel(3):04x}"
        if hi==0xD: return 3,f"DJNZ {dr(b(1))},{rel(3):04x}"
        if hi==0xF: return 2,f"MOV {dr(b(1))},A"
        return 1,"DB a5"
    if lo==4:
        n={2:"ADD A,",3:"ADDC A,",4:"ORL A,",5:"ANL A,",6:"XRL A,",7:"MOV A,",9:"SUBB A,"}
        if hi in n: return 2,n[hi]+f"#{b(1):02x}"
        return {0:(1,"INC A"),1:(1,"DEC A"),8:(1,"DIV AB"),0xA:(1,"MUL AB"),0xB:(3,f"CJNE A,#{b(1):02x},{rel(3):04x}"),0xC:(1,"SWAP A"),0xD:(1,"DA A"),0xE:(1,"CLR A"),0xF:(1,"CPL A")}[hi]
    if lo==0:
        return {0:(1,"NOP"),1:(3,f"JBC {bt(b(1))},{rel(3):04x}"),2:(3,f"JB {bt(b(1))},{rel(3):04x}"),3:(3,f"JNB {bt(b(1))},{rel(3):04x}"),4:(2,f"JC {rel(2):04x}"),5:(2,f"JNC {rel(2):04x}"),6:(2,f"JZ {rel(2):04x}"),7:(2,f"JNZ {rel(2):04x}"),8:(2,f"SJMP {rel(2):04x}"),9:(3,f"MOV DPTR,#{b(1)<<8|b(2):04x}"),0xA:(2,f"ORL C,/{bt(b(1))}"),0xB:(2,f"ANL C,/{bt(b(1))}"),0xC:(2,f"PUSH {dr(b(1))}"),0xD:(2,f"POP {dr(b(1))}"),0xE:(1,"MOVX A,@DPTR"),0xF:(1,"MOVX @DPTR,A")}[hi]
    if lo==2:
        return {0:(3,f"LJMP {b(1)<<8|b(2):04x}"),1:(3,f"LCALL {b(1)<<8|b(2):04x}"),2:(1,"RET"),3:(1,"RETI"),4:(2,f"ORL {dr(b(1))},A"),5:(2,f"ANL {dr(b(1))},A"),6:(2,f"XRL {dr(b(1))},A"),7:(2,f"ORL C,{bt(b(1))}"),8:(2,f"ANL C,{bt(b(1))}"),9:(2,f"MOV {bt(b(1))},C"),0xA:(2,f"MOV C,{bt(b(1))}"),0xB:(2,f"CPL {bt(b(1))}"),0xC:(2,f"CLR {bt(b(1))}"),0xD:(2,f"SETB {bt(b(1))}"),0xE:(1,"MOVX A,@R0"),0xF:(1,"MOVX @R0,A")}[hi]
    return {0:(1,"RR A"),1:(1,"RRC A"),2:(1,"RL A"),3:(1,"RLC A"),4:(3,f"ORL {dr(b(1))},#{b(2):02x}"),5:(3,f"ANL {dr(b(1))},#{b(2):02x}"),6:(3,f"XRL {dr(b(1))},#{b(2):02x}"),7:(1,"JMP @A+DPTR"),8:(1,"MOVC A,@A+PC"),9:(1,"MOVC A,@A+DPTR"),0xA:(1,"INC DPTR"),0xB:(1,"CPL C"),0xC:(1,"CLR C"),0xD:(1,"SETB C"),0xE:(1,"MOVX A,@R1"),0xF:(1,"MOVX @R1,A")}[hi]
if __name__=="__main__":
    for a in sys.argv[2:]:
        s,e=[int(x,16) for x in a.split("-")]; print(f"---- {s:04x}-{e:04x}")
        p=s
        while p<e:
            n,t=one(p); print(f"{p:05x}: {d[p:p+n].hex():8s} {t}"); p+=n
