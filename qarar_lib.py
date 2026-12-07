"""qarar decision library. Free tools only (numpy, scipy/HiGHS). Pure functions, JSON in/out.
solve(req) -> {status, candidate, metrics, shadow_prices?, gap?, checked_by_compute}
checked_by_compute is False here: the host (feasibility app) must re-verify with compute() and set it."""
import itertools, math, numpy as np, scipy.sparse as sps
from scipy.optimize import linprog, milp, LinearConstraint, Bounds, linear_sum_assignment
from scipy.stats import norm

def _lp(req):
    v=req["variables"];n=len(v);c=np.array(req["objective"]["coef"],float)
    sgn=-1 if req["objective"].get("sense","max")=="max" else 1
    rows=[];cols=[];vals=[];b=[]
    for r,k in enumerate(req.get("constraints",[])):
        if "idx" in k:   # sparse row: {"idx":[var indexes],"val":[coefficients],"rhs":..}
            rows+= [r]*len(k["idx"]);cols+=list(k["idx"]);vals+=list(k["val"])
        else:
            nz=[(i,a) for i,a in enumerate(k["coef"]) if a!=0];rows+=[r]*len(nz);cols+=[i for i,_ in nz];vals+=[a for _,a in nz]
        b.append(k["rhs"])
    A=sps.csr_matrix((vals,(rows,cols)),shape=(len(b),n)) if b else None
    if np.isnan(np.array(vals,float)).any() or np.isnan(c).any(): return {"status":"invalid input: NaN","checked_by_compute":False}
    bounds=[(x["lo"],x["hi"]) for x in v]
    integ=np.array([1 if x.get("integer") else 0 for x in v])
    if integ.any():
        r=milp(sgn*c,constraints=[LinearConstraint(A,-np.inf,np.array(b))] if A is not None else [],
               integrality=integ,bounds=Bounds([x[0] for x in bounds],[x[1] for x in bounds]),
               options={"time_limit":req.get("time_limit_s",10)})
        if r.x is None: return {"status":"no feasible solution found","checked_by_compute":False}
        st="optimal found" if r.status==0 else "best found not proven optimal"
        return {"status":st,"candidate":dict(zip([x["name"] for x in v],np.round(r.x,4).tolist())),
                "metrics":{"objective":float(sgn*r.fun)},"gap":float(getattr(r,"mip_gap",0) or 0),"checked_by_compute":False}
    r=linprog(sgn*c,A_ub=A,b_ub=b if b else None,bounds=bounds,method="highs")
    if r.status!=0: return {"status":"no feasible solution found","checked_by_compute":False}
    sp=(sgn*r.ineqlin.marginals).tolist() if A is not None else []
    return {"status":"optimal found","candidate":dict(zip([x["name"] for x in v],np.round(r.x,4).tolist())),
            "metrics":{"objective":float(sgn*r.fun)},"shadow_prices":sp,"checked_by_compute":False}

def solve(req):
    out=_lp(req)
    # robust check: re-solve each scenario range (rhs multipliers) and report worst case
    sc=req.get("scenarios",{}).get("rhs_mult")
    if sc and out.get("candidate"):
        w=[]
        for m in sc:
            r2=dict(req);r2["constraints"]=[dict(k,rhs=k["rhs"]*m) for k in req["constraints"]];r2["scenarios"]={}
            o=_lp(r2);w.append(o["metrics"]["objective"] if "metrics" in o else None)
        out["metrics"]["scenario_objectives"]=dict(zip(map(str,sc),w))
    return out

def _two_opt(n,tot):
    best=list(range(n));imp=True
    while imp:
        imp=False
        for i in range(n-1):
            for j in range(i+1,n):
                q=best[:i]+best[i:j+1][::-1]+best[j+1:]
                if tot(q)<tot(best)-1e-9: best=q;imp=True
    return best

def sequence(jobs,setup,time_limit_s=20,workers=2):
    """Min total changeover over an open path. CP-SAT (OR-Tools) with time limit; 2-opt fallback.
    Times scaled x100 and rounded to integers (setup hours to 0.01 h)."""
    n=len(jobs);tot=lambda p:sum(setup(jobs[p[i]],jobs[p[i+1]]) for i in range(n-1))
    fifo=tot(list(range(n)))
    if n<=2: o=list(range(n));return {"status":"optimal found","order":o,"hours":tot(o),"fifo_hours":fifo,"checked_by_compute":False}
    try:
        from ortools.sat.python import cp_model
        m=cp_model.CpModel();lit={};arcs=[]
        for a in range(n+1):
            for b in range(n+1):
                if a!=b: l=m.NewBoolVar(f"a{a}_{b}");lit[a,b]=l;arcs.append((a,b,l))
        m.AddCircuit(arcs)
        m.Minimize(sum(int(round(setup(jobs[a],jobs[b])*100))*lit[a,b] for a in range(n) for b in range(n) if a!=b))
        sv=cp_model.CpSolver();sv.parameters.max_time_in_seconds=time_limit_s;sv.parameters.num_workers=workers
        hint=_two_opt(n,tot) if n>12 else None
        if hint:
            nxt={hint[k]:hint[k+1] for k in range(n-1)};
            for a in range(n+1):
                for b in range(n+1):
                    if a!=b:
                        v=(a==n and b==hint[0]) or (b==n and a==hint[-1]) or (a<n and nxt.get(a)==b)
                        m.AddHint(lit[a,b],int(v))
        st=sv.Solve(m)
        if st in (cp_model.OPTIMAL,cp_model.FEASIBLE):
            succ={a:b for (a,b),l in lit.items() if sv.Value(l)};o=[];cur=succ[n]
            while cur!=n: o.append(cur);cur=succ[cur]
            res={"status":"optimal found" if st==cp_model.OPTIMAL else "best found not proven optimal","order":o,"hours":tot(o),"fifo_hours":fifo,"checked_by_compute":False}
            if st==cp_model.FEASIBLE: res["bound_hours"]=sv.BestObjectiveBound()/100
            return res
    except ImportError: pass
    o=_two_opt(n,tot);return {"status":"best found not proven optimal","order":o,"hours":tot(o),"fifo_hours":fifo,"checked_by_compute":False}

def batch_size(D,S,h,P,cap_run=None):
    """EPQ per product; cap_run limits run size (e.g. shelf life/storage). D demand/mo, S setup cost, h hold/ton/mo, P capacity/mo"""
    D,S,h,P=map(np.asarray,(D,S,h,P));q=np.sqrt(2*D*S/(h*(1-D/P)))
    if cap_run is not None: q=np.minimum(q,cap_run)
    return {"status":"optimal found","batch":q.round(1).tolist(),"cost":float((D/q*S+q/2*(1-D/P)*h).sum()),"checked_by_compute":False}

def crew(cost):
    c=np.asarray(cost,float);r,k=linear_sum_assignment(c)
    return {"status":"optimal found","assign":list(zip(r.tolist(),k.tolist())),"cost":float(c[r,k].sum()),"checked_by_compute":False}

def reorder(demand_mo,lead_days,sd_mo,order_cost,hold_cost_t_mo,service=.95):
    eoq=math.sqrt(2*demand_mo*12*order_cost/(hold_cost_t_mo*12));lt=lead_days/30
    ss=norm.ppf(service)*sd_mo*math.sqrt(lt)
    return {"status":"optimal found","eoq":float(eoq),"safety":float(ss),"rop":float(demand_mo*lt+ss),"checked_by_compute":False}
