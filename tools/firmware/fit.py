import csv,sys
rows=[tuple(map(float,r)) for r in csv.reader(open(sys.argv[1]))]
P={"Balanced":(85,35,65,2,60,35,55,2,75),"Cool":(98,35,65,3,60,35,55,3,100),"Quiet":(95,35,65,1,60,32,55,1,65)}
def sim(p,off,lag):
    c1,d1,t1,s1,c2,d2,t2,s2,mx=p; cur=None; out=[]; h=[]; up=dn=0
    for i,(t,rpm,cpu,dimm) in enumerate(rows):
        h.append(cpu); T=sum(h[-lag:])/len(h[-lag:])+off
        if T>=c1 or dimm>=c2: cur=mx; up=dn=0; out.append(cur); continue
        f=lambda x,a,b,s: a if x<=b else min(a+(x-b)*s,mx)
        tgt=max(f(T,d1,t1,s1),f(dimm,d2,t2,s2))
        if cur is None: cur=tgt
        if tgt<cur-0.5:
            if dn: cur-=1; dn=0
            else: dn=1
        elif tgt>cur+0.5:
            if up: cur+=1; up=0
            else: up=1
        else: cur=tgt; up=dn=0
        out.append(cur)
    return out
def reg(x,y):
    n=len(x); mx=sum(x)/n; my=sum(y)/n; sxx=sum((a-mx)**2 for a in x); sxy=sum((a-mx)*(b-my) for a,b in zip(x,y)); syy=sum((b-my)**2 for b in y)
    if sxx==0: return 0,my,0,0
    b=sxy/sxx; a=my-b*mx; r2=sxy**2/(sxx*syy); rm=(sum((yy-a-b*xx)**2 for xx,yy in zip(x,y))/n)**.5
    return b,a,r2,rm
rpm=[r[1] for r in rows][20:]
for n,p in P.items():
    best=max(((reg(sim(p,o,l)[20:],rpm),o,l) for o in (0,) for l in (1,3,5,10,15)),key=lambda z:z[0][2])
    (b,a,r2,rm),o,l=best; print(f"{n:9s} R2={r2:.3f} rms={rm:.0f}rpm slope={b:.1f}rpm/% icpt={a:.0f} avg-window={l}s")
print("max rpm",max(rpm),"min",min(rpm)); hi=[r for r in rows if r[1]>4450]; print("samples>4450:",len(hi),"spread",min(r[1] for r in hi),max(r[1] for r in hi))
print("first t with cpu>=85:",[int(r[0]) for r in rows if r[2]>=85][:8],"dimm>=60:",[int(r[0]) for r in rows if r[3]>=60][:3])
