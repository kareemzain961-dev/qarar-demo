"""qarar UI v2: inputs drive the calculation. python ui2.py -> http://127.0.0.1:8771/ui  (dummy data)"""
import copy,threading,time
from flask import Flask,request,redirect
import qarar_lib as Q, app as qa, ui as U
from ui import shell
W=Flask("ui2")
DEF=dict(
 prod=[["كهرباء 16 مم",6800,4900,60,2.86,.97],["كهرباء 25 مم",6400,4700,50,2.0,.97],["صرف 50 مم",5900,4500,70,1.25,.96],["ري 63 مم",6100,4300,40,1.43,.96]],
 res=[300,140],
 jobs=[["16","أحمر"],["25","أبيض"],["50","رمادي"],["63","أزرق"],["16","أبيض"],["50","رمادي"]],
 setup=[1.5,0.5,0.75],
 batch=[[55,600,60,154],[45,600,60,220],[60,750,55,352],[38,750,55,308]], cap=60,
 crew=[[44,41,52],[38,46,48],[45,43,40]])
S=copy.deepcopy(DEF)
def num(x,d=0.0):
    try:
        v=float(str(x).replace(",","."));return v if v==v else d
    except: return d
@W.post("/ui/save")
def save():
    f=request.form
    for i,p in enumerate(S["prod"]):
        p[0]=f.get(f"p{i}n",p[0])
        for j in range(1,6): p[j]=num(f.get(f"p{i}_{j}"),p[j])
    S["res"]=[num(f.get("r0"),S["res"][0]),num(f.get("r1"),S["res"][1])]
    for i,j in enumerate(S["jobs"]): j[0]=f.get(f"j{i}d",j[0]);j[1]=f.get(f"j{i}c",j[1])
    S["setup"]=[num(f.get(f"s{k}"),S["setup"][k]) for k in range(3)]
    for i,b in enumerate(S["batch"]):
        for k in range(4): b[k]=num(f.get(f"b{i}_{k}"),b[k])
    S["cap"]=num(f.get("cap"),S["cap"])
    for i in range(3):
        for k in range(3): S["crew"][i][k]=num(f.get(f"c{i}_{k}"),S["crew"][i][k])
    return redirect("/ui/mix")
@W.get("/ui/reset")
def reset():
    global S
    S.clear();S.update(copy.deepcopy(DEF));return redirect("/ui")
def inp(n,v,w=80,cls=""): return f'<input class="{cls}" name="{n}" value="{v}" style="width:{w}px">'
@W.get("/ui")
def form():
    P=S["prod"]
    pr="".join(f'<tr><td>{inp(f"p{i}n",p[0],140,"n")}</td>'+"".join(f"<td>{inp(f'p{i}_{j}',p[j])}</td>" for j in range(1,6))+"</tr>" for i,p in enumerate(P))
    jb="".join(f'<tr><td>{i+1}</td><td>{inp(f"j{i}d",j[0],60)}</td><td>{inp(f"j{i}c",j[1],90)}</td></tr>' for i,j in enumerate(S["jobs"]))
    bt="".join(f'<tr><td>{P[i][0]}</td>'+"".join(f"<td>{inp(f'b{i}_{k}',S['batch'][i][k])}</td>" for k in range(4))+"</tr>" for i in range(4))
    cr="".join(f'<tr><td>الطاقم {"أبج"[i]}</td>'+"".join(f"<td>{inp(f'c{i}_{k}',S['crew'][i][k])}</td>" for k in range(3))+"</tr>" for i in range(3))
    b=f'''<form method="post" action="/ui/save">
<div class="card"><h2>1) المنتجات</h2><table><tr><th>المنتج</th><th>سعر البيع/طن</th><th>التكلفة/طن</th><th>أقصى طلب</th><th>ساعات/طن</th><th>راتنج/طن</th></tr>{pr}</table>
<p>المتاح: ساعات اكسترودر {inp("r0",S["res"][0])} راتنج (طن) {inp("r1",S["res"][1])}</p></div>
<div class="card"><h2>2) أوامر التشغيل وأوقات التغيير</h2><table style="width:auto"><tr><th>#</th><th>المقاس (مم)</th><th>اللون</th></tr>{jb}</table>
<p>تغيير مقاس أساسي (س) {inp("s0",S["setup"][0],60)} لكل درجة مقاس (الترتيب بين المقاسات) {inp("s1",S["setup"][1],60)} تغيير لون (س) {inp("s2",S["setup"][2],60)}</p></div>
<div class="card"><h2>3) الدفعة</h2><table><tr><th>المنتج</th><th>طلب/شهر</th><th>تكلفة تجهيز</th><th>تخزين/طن/شهر</th><th>طاقة/شهر</th></tr>{bt}</table><p>سقف حجم الدفعة (طن) {inp("cap",S["cap"],60)}</p></div>
<div class="card"><h2>4) تكلفة عمالة/طن: طاقم على خط</h2><table style="width:auto"><tr><th></th><th>خط 1</th><th>خط 2</th><th>خط 3</th></tr>{cr}</table></div>
<button class="btn" style="border:0;font-family:inherit;font-size:14px;cursor:pointer">احسب</button><a class="btn s" href="/ui/reset">رجّع القيم الأصلية</a></form>'''
    return shell(b,"in")
def mixpage():
    P=S["prod"];rq={"variables":[{"name":p[0],"lo":0,"hi":p[3]} for p in P],"objective":{"sense":"max","coef":[p[1]-p[2] for p in P]},
      "constraints":[{"coef":[p[4] for p in P],"rhs":S["res"][0]},{"coef":[p[5] for p in P],"rhs":S["res"][1]}],"scenarios":{"rhs_mult":[.9,1,1.1]}}
    r=Q.solve(rq);r["verification"]=qa.default_verify(rq,r)
    if "candidate" not in r: return shell(f'<div class="card"><h2>{r["status"]}</h2></div>',"mix")
    c=r["candidate"];mx=max(p[3] for p in P) or 1
    sc=min(S["res"][0]/max(1e-9,sum(p[3]*p[4] for p in P)),S["res"][1]/max(1e-9,sum(p[3]*p[5] for p in P)),1)
    naive=sum((p[1]-p[2])*p[3]*sc for p in P);sp=r["shadow_prices"]
    bars="".join(f'<div style="display:grid;grid-template-columns:120px 1fr;gap:8px"><div>{k}</div><div class="bw"><div class="bar" style="width:{v/mx*100}%"></div><span>{v:.1f} طن</span></div></div>' for k,v in c.items())
    used=[sum(k["coef"][i]*list(c.values())[i] for i in range(4)) for k in rq["constraints"]]
    b=f'''<div class="card"><h2>خليط الإنتاج الشهري الأمثل <span class="badge ok">{r["status"]}</span> <span class="badge ok">تحقق مستقل: {"نجح" if r["verification"]["ok"] else "فشل"}</span></h2>{bars}
<div class="kpi" style="margin-top:10px"><div class="k"><b>{naive:,.0f}</b>خطة تناسبية (ريال)</div><div class="k good"><b>{r["metrics"]["objective"]:,.0f}</b>الخطة المثلى ({r["metrics"]["objective"]-naive:+,.0f})</div><div class="k"><b>{sp[0]:,.0f}</b>قيمة ساعة اكسترودر زيادة ({used[0]:.0f}/{S["res"][0]:.0f})</div><div class="k"><b>{sp[1]:,.0f}</b>قيمة طن راتنج زيادة ({used[1]:.0f}/{S["res"][1]:.0f})</div></div></div>
<div class="card"><h2>لو الحدود اتغيرت ±10%</h2><div class="kpi">{"".join(f'<div class="k"><b>{v:,.0f}</b>الحدود x{k}</div>' for k,v in r["metrics"]["scenario_objectives"].items())}</div></div>'''
    return shell(b,"mix")
W.add_url_rule("/ui/mix","mix",mixpage)
def opspage():
    J=[tuple(j) for j in S["jobs"]];s0,s1,s2=S["setup"]
    ladder={v:i for i,v in enumerate(sorted({j[0] for j in J},key=lambda x:(num(x),x)))}
    def f(a,b):
        d=abs(ladder[a[0]]-ladder[b[0]])
        return (a[0]!=b[0])*(s0+s1*d)+(a[1]!=b[1])*s2
    s=Q.sequence(J,f);D,Sc,h,Pc=[list(x) for x in zip(*S["batch"])]
    try: bt=Q.batch_size(D,Sc,h,Pc,cap_run=S["cap"]);bcost=f'{bt["cost"]:,.0f}';bv=bt["batch"]
    except Exception: bv=["غير ممكن (طلب أكبر من الطاقة)"]*4;bcost="-"
    cr=Q.crew(S["crew"]);nm=[p[0] for p in S["prod"]];naive=sum(S["crew"][i][i] for i in range(3))
    seq="".join(f'<td>{J[i][0]} مم {J[i][1]}</td>' for i in s["order"])
    b=f'''<div class="card"><h2>ترتيب أوامر التشغيل <span class="badge ok">{s["status"]}</span></h2><table><tr>{seq}</tr></table>
<div class="kpi" style="margin-top:8px"><div class="k"><b>{s["fifo_hours"]:.2f} س</b>بترتيب الورود</div><div class="k good"><b>{s["hours"]:.2f} س</b>بالترتيب الأمثل</div></div></div>
<div class="card"><h2>حجم الدفعة (سقف {S["cap"]:.0f} طن)</h2><table><tr><th>المنتج</th>{"".join(f"<th>{n}</th>" for n in nm)}</tr><tr><td>الدفعة (طن)</td>{"".join(f"<td>{x}</td>" for x in bv)}</tr></table><p>تكلفة تجهيز+تخزين شهريا: {bcost} ريال</p></div>
<div class="card"><h2>توزيع الطواقم</h2><p>{"، ".join(f"الطاقم {'أبج'[a]} ← خط {k+1}" for a,k in cr["assign"])}</p><div class="kpi"><div class="k"><b>{naive:.0f}</b>حسب الترتيب</div><div class="k good"><b>{cr["cost"]:.0f}</b>الأمثل</div></div></div>'''
    return shell(b,"ops")
W.add_url_rule("/ui/ops","ops",opspage)
@W.get("/ui/verify")
def verify(): return U.ver()
if __name__=="__main__":
    threading.Thread(target=lambda:U.mock.run(port=8791),daemon=True).start()
    threading.Thread(target=lambda:U.vb2.app.run(port=8766),daemon=True).start();time.sleep(1);W.run(port=8771)
