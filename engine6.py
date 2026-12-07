"""v5: + objective weights, duals, baselines. Hierarchical model + solve. Hierarchy file drives everything. Dantzig-Wolfe: each plant solved alone, coordinated by group prices, then rolled up."""
import numpy as np,time,json,copy
from scipy.optimize import linprog
def plants(h):
    out=[]
    def walk(n,anc):
        if n["level"]=="plant": out.append((n,anc))
        for c in n.get("children",[]): walk(c,anc+[n])
    walk(h["tree"],[]);return out
def nodes(h):
    out=[]
    def walk(n,par):
        out.append((n,par))
        for c in n.get("children",[]): walk(c,n)
    walk(h["tree"],None);return out
def scale_caps(n,sc):
    c=dict(n.get("caps",{}))
    if "resin" in c: c["resin"]*=sc["rm"]
    if "energy" in c: c["energy"]*=sc["em"]
    return c
SV=2500.0;EV=2500.0  # demo: SAR value per tonne delivered / SAR per energy unit at weight 1
def build(h,sc):
    w=sc.get('w') or dict(wp=1,ws=0,we=0)
    P=h["products"];pm={p["id"]:p for p in P};PL=plants(h);rows=[];caps=[]
    # coupling rows: group energy, bl resin, area cooling, product demand per bl
    def addrow(key,cap): rows.append(key);caps.append(cap)
    for n,par in nodes(h):
        c=scale_caps(n,sc)
        for res,cap in c.items(): addrow((n["id"],res),cap)
    for p in P: addrow(("demand",p["id"]),p["demand"]*sc["dm"])
    sites=[]
    for n,anc in PL:
        bl=[a for a in anc if a["level"]=="bl"][0]["bl"];area=[a for a in anc if a["level"]=="area"][0]["id"];blid=[a for a in anc if a["level"]=="bl"][0]["id"]
        prods=[p for p in P if p["bl"]==bl];names=[];c=[];ct=[];ub=[];Aloc=[];ids=[]
        f=n["freight"]*h["fx_to_SAR"][n["cur"]]/h["unit_to_t"][n["unit"]]
        for li in range(2):
            for p in prods:
                names.append(f'{n["name"]}|خط{li+1}|{p["name"]}');ids.append((n["id"],li,p["id"]))
                ub.append(0.0 if (li==1 and p["id"] in n["no2"]) else p["demand"]*sc["dm"])
                m0=p["price"]*sc["pm"]-p["cost"]*sc["cm"]*n["cost_mult"]-f;ct.append(m0)
                c.append(w["wp"]*m0+w["ws"]*SV-w["we"]*EV*p["energy"])
        nv=len(names);A=np.zeros((2,nv))
        for j,(pid,li,prid) in enumerate([(i[0],i[1],i[2]) for i in ids]): A[li,j]=pm[prid]["hrs"]
        b=np.array([0.0 if sc["out"]==n["id"] else n["lines"][0],0.0 if sc["out"]==n["id"] else n["lines"][1]])
        G=np.zeros((len(rows),nv))
        for r,(key,res) in enumerate(rows):
            for j,(pid,li,prid) in enumerate(ids):
                p=pm[prid]
                if key=="demand": G[r,j]=1.0 if res==prid else 0.0
                elif key==blid and res=="resin": G[r,j]=p["resin"]
                elif key==area and res=="cooling": G[r,j]=p["cooling"]
                elif key==h["tree"]["id"] and res=="energy": G[r,j]=p["energy"]
        sites.append(dict(id=n["id"],name=n["name"],names=names,c=np.array(c),ct=np.array(ct),ub=np.array(ub),A=A,b=b,G=G,ids=ids))
    return dict(sites=sites,rows=rows,caps=np.array(caps,float))
def mono(m):
    S=m["sites"];c=-np.concatenate([s["c"] for s in S]);ns=[len(s["c"]) for s in S];off=np.cumsum([0]+ns);N=off[-1]
    A=[];b=[]
    for k,s in enumerate(S):
        for r in range(2):
            row=np.zeros(N);row[off[k]:off[k+1]]=s["A"][r];A.append(row);b.append(s["b"][r])
    G=np.hstack([s["G"] for s in S]);A=np.vstack([np.array(A),G]);b=np.concatenate([b,m["caps"]])
    ub=np.concatenate([s["ub"] for s in S]);t=time.time()
    r=linprog(c,A_ub=A,b_ub=b,bounds=list(zip([0]*N,ub)),method="highs");dt=time.time()-t
    return (-r.fun,r.x,dt,A,b) if r.status==0 else (None,None,dt,A,b)
def dw(m,tol=1e-7,maxit=400):
    S=m["sites"];caps=m["caps"];t0=time.time();cols=[[(np.zeros(len(s["c"])),0.0,np.zeros(len(caps)))] for s in S];sub_t=0;mas_t=0
    for it in range(maxit):
        v=[];Gm=[];own=[]
        for k,cl in enumerate(cols):
            for (x,val,g) in cl: v.append(val);Gm.append(g);own.append(k)
        n=len(v);E=np.zeros((len(S),n))
        for j,k in enumerate(own): E[k,j]=1
        t=time.time();ms=linprog(-np.array(v),A_ub=np.array(Gm).T,b_ub=caps,A_eq=E,b_eq=np.ones(len(S)),bounds=(0,None),method="highs");mas_t+=time.time()-t
        if ms.status!=0: return None
        pi=-ms.ineqlin.marginals;mu=-ms.eqlin.marginals;new=0;t=time.time()
        for k,s in enumerate(S):
            r=linprog(-(s["c"]-s["G"].T@pi),A_ub=s["A"],b_ub=s["b"],bounds=list(zip([0]*len(s["c"]),s["ub"])),method="highs")
            if -r.fun-mu[k]>tol*max(1,abs(mu[k])): cols[k].append((r.x,float(s["c"]@r.x),s["G"]@r.x));new+=1
        sub_t+=time.time()-t
        if new==0:break
    lam=ms.x;idx=0;X=[]
    for k,cl in enumerate(cols):
        x=np.zeros(len(S[k]["c"]))
        for (xc,val,g) in cl: x+=lam[idx]*xc;idx+=1
        X.append(np.where(np.abs(x)<1e-9,0,x))
    return dict(obj=-ms.fun,X=X,iters=it+1,cols=sum(len(c) for c in cols),time=time.time()-t0,master_t=mas_t,sub_t=sub_t)
def synth(h,k):
    """replicate areas k times (dummy scale test); caps scale with k"""
    h=copy.deepcopy(h)
    for bl in h["tree"]["children"]:
        base=copy.deepcopy(bl["children"]);ar=[]
        for r in range(k):
            for a in copy.deepcopy(base):
                a["id"]+=f"_{r}";a["name"]+=f"-{r}"
                for p in a["children"]: p["id"]+=f"_{r}";p["name"]+=f"-{r}"
                ar.append(a)
        bl["children"]=ar;bl["caps"]["resin"]*=k
    h["tree"]["caps"]["energy"]*=k
    for p in h["products"]: p["demand"]*=k
    return h

def mono_duals(m):
    """monolithic LP with duals. y = shadow prices (objective units per unit of RHS), rows: 2 line-hour rows per plant, then coupling rows"""
    S=m["sites"];c=-np.concatenate([s["c"] for s in S]);ns=[len(s["c"]) for s in S];off=np.cumsum([0]+ns);N=off[-1];A=[];b=[]
    for k,s in enumerate(S):
        for r in range(2):
            row=np.zeros(N);row[off[k]:off[k+1]]=s["A"][r];A.append(row);b.append(s["b"][r])
    G=np.hstack([s["G"] for s in S]);A=np.vstack([np.array(A),G]);b=np.concatenate([b,m["caps"]]);ub=np.concatenate([s["ub"] for s in S])
    r=linprog(c,A_ub=A,b_ub=b,bounds=list(zip([0]*N,ub)),method="highs")
    if r.status!=0: return None
    return dict(obj=-r.fun,x=r.x,y=-r.ineqlin.marginals,nS=len(S),off=off)
def baseline(m,mode):
    """rule-based baseline plans (demo-defined, NOT a real company plan): 'order' fills products in catalogue order; 'margin' fills by margin per hour, plant by plant"""
    rem=m["caps"].copy();X=[]
    for s in m["sites"]:
        x=np.zeros(len(s["c"]));hrs=s["b"].copy();idx=list(range(len(x)))
        if mode=="margin": idx.sort(key=lambda j:-s["ct"][j]/max(1e-9,s["A"][:,j].sum()))
        for j in idx:
            if mode=="margin" and s["ct"][j]<=0: continue
            li=0 if s["A"][0,j]>0 else 1;hh=s["A"][li,j];cap=min(s["ub"][j],hrs[li]/hh);g=s["G"][:,j]
            for r in range(len(rem)):
                if g[r]>1e-12: cap=min(cap,rem[r]/g[r])
            cap=max(cap,0.0);x[j]=cap;hrs[li]-=cap*hh;rem=rem-g*cap
        X.append(x)
    return X
def violation(m,X):
    """largest constraint violation of a plan (0 = feasible)"""
    v=0.0;tot=np.zeros(len(m["caps"]))
    for s,x in zip(m["sites"],X):
        v=max(v,float(np.max(s["A"]@x-s["b"])),float(np.max(x-s["ub"])),float(-x.min()));tot+=s["G"]@x
    return max(v,float(np.max(tot-m["caps"])))
