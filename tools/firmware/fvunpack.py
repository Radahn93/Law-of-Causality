# minimal FFS walker: decompress every GUID/compression section, dump PE/TE + names
import sys,os,lzma,struct,subprocess,hashlib
out=sys.argv[2]; os.makedirs(out,exist_ok=True); S=os.path.dirname(os.path.abspath(sys.argv[0]))
seen=set(); names={}; n=[0]
def guid(b): a,c,e=struct.unpack("<IHH",b[:8]); return f"{a:08x}-{c:04x}-{e:04x}-{b[8:10].hex()}-{b[10:16].hex()}"
def tiano(b):
    p=f"{out}/.t"; open(p,"wb").write(b); r=subprocess.run([S+"/efidec",p,p+".o"],capture_output=True,text=True)
    return open(p+".o","rb").read() if r.stdout.startswith("ok") else None
def sections(d,g,depth):
    o=0; pe=[];ui=None
    while o+4<=len(d):
        sz=int.from_bytes(d[o:o+3],"little"); t=d[o+3]; h=4
        if sz==0xffffff: sz=int.from_bytes(d[o+4:o+8],"little"); h=8
        if sz<h or o+sz>len(d): break
        b=d[o+h:o+sz]
        if t==1:
            x=b[5:] if b[4]==0 else tiano(b[5:])
            if x: r=sections(x,g,depth+1); pe+=r[0]; ui=ui or r[1]
        elif t==2:
            gg=guid(b[:16]); off=int.from_bytes(b[16:18],"little")-h; x=None; p=b[off:]
            if gg.startswith("ee4e5898"):
                try: x=lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(p)
                except Exception as e: print("lzma fail",e)
            elif gg.startswith("a31280ad"): x=tiano(p)
            else: x=p
            if x: r=sections(x,g,depth+1); pe+=r[0]; ui=ui or r[1]
        elif t in(0x10,0x12): pe.append((t,b))
        elif t==0x15: ui=b.decode("utf-16le","ignore").rstrip("\0")
        elif t==0x17: volume(b,depth+1)
        elif t in(0x18,0x19): pe.append((t,b))
        o+=(sz+3)&~3
    return pe,ui
def volume(d,depth=0):
    if d[40:44]!=b"_FVH": return
    L=int.from_bytes(d[32:40],"little"); hl=int.from_bytes(d[48:50],"little"); eh=int.from_bytes(d[52:54],"little")
    o=hl
    if eh: o=eh+int.from_bytes(d[eh+16:eh+20],"little")
    o=(o+7)&~7
    while o+24<=min(L,len(d)):
        h=d[o:o+24]
        if h==b"\xff"*24: break
        sz=int.from_bytes(h[20:23],"little"); hs=24
        if h[19]&1: sz=int.from_bytes(d[o+24:o+32],"little"); hs=32
        if sz<hs or o+sz>len(d): break
        g=guid(h[:16]); t=h[18]; b=d[o+hs:o+sz]
        if t not in(1,0xf0):
            pe,ui=sections(b,g,depth)
            for i,(k,x) in enumerate(pe):
                hh=hashlib.sha1(x).hexdigest()
                if hh in seen: continue
                seen.add(hh); nm=f"{t:02x}_{ui or 'noname'}_{g[:8]}_{i}_{k:02x}".replace("/","_"); open(f"{out}/{nm}.efi","wb").write(x); n[0]+=1
        elif t==1: 
            nm=f"01_raw_{g[:8]}"; open(f"{out}/{nm}.efi","wb").write(b); n[0]+=1
        o+=(sz+7)&~7
d=open(sys.argv[1],"rb").read(); i=0
while (i:=d.find(b"_FVH",i))>=0:
    volume(d[i-40:]); i+=4
print("files",n[0])
