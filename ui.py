"""Standalone qarar web UI (dummy data). python ui.py -> http://127.0.0.1:8770/ui"""
import os,json,threading,time,html
from flask import Flask,request,jsonify,render_template_string
import qarar_lib as Q, app as qa, vb2
os.environ["FEAS_VERIFY_URL"]="http://127.0.0.1:8791/p/1/verify";os.environ["FEAS_VERIFY_TOKEN"]="s3cret"
os.environ["VERIFY_URL"]="http://127.0.0.1:8766/verify"
# DUMMY compute() endpoint standing in for the real RAKEEZ one (rule: lp<=0.6, ly>=5)
mock=Flask("mock")
@mock.post("/p/1/verify")
def _v():
    b=request.get_json();ok=b["lp"]<=0.6 and b["ly"]>=5;return jsonify(feasible=ok,npv=1.8e6 if ok else -2e5,agree=True)
ui=Flask("ui")
P=[("كهرباء 16 مم",6800,4900,60,2.86,.97),("كهرباء 25 مم",6400,4700,50,2.0,.97),("صرف 50 مم",5900,4500,70,1.25,.96),("ري 63 مم",6100,4300,40,1.43,.96)]
CSS="""@font-face{font-family:K;src:local('Noto Kufi Arabic')}body{font-family:'Noto Kufi Arabic',sans-serif;background:#f4f6f8;margin:0;color:#1d2b36;font-size:14px}
header{background:#0b3c5d;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}header b{font-size:20px}
nav a{color:#cfe6f5;margin-inline-start:18px;text-decoration:none}nav a.on{color:#fff;border-bottom:2px solid #fff}
.w{padding:18px 24px;max-width:1100px;margin:auto}.card{background:#fff;border-radius:12px;padding:14px 18px;box-shadow:0 1px 3px #0002;margin-bottom:14px}
h2{font-size:16px;color:#0b3c5d;margin:0 0 8px}table{width:100%;border-collapse:collapse}td,th{border-bottom:1px solid #e3e8ec;padding:6px;text-align:center}th{color:#5a6b78}
input{width:80px;padding:4px;border:1px solid #bcc7d0;border-radius:6px;text-align:center;font-family:inherit}input.n{width:150px;text-align:right}
.btn{display:inline-block;background:#1b8a4b;color:#fff;padding:9px 22px;border-radius:8px;text-decoration:none;margin-inline-end:10px}.btn.s{background:#3a86c8}
.warn{background:#fff4d6;border:1px solid #e6c45a;padding:6px 10px;border-radius:8px;margin-bottom:12px}.kpi{display:flex;gap:10px}.k{flex:1;background:#eef5f9;border-radius:8px;padding:8px;text-align:center}.k b{display:block;font-size:20px;color:#0b3c5d}.good b{color:#1b8a4b}.bad b{color:#c0392b}
.bw{background:#edf1f4;border-radius:5px;height:20px;position:relative;margin:3px 0}.bar{height:20px;border-radius:5px;background:#1b8a4b}.bw span{position:absolute;top:0;color:#fff;font-weight:600;inset-inline-start:8px;line-height:20px;font-size:12px}
.badge{display:inline-block;padding:3px 10px;border-radius:12px;font-size:12px;color:#fff}.ok{background:#1b8a4b}.no{background:#c0392b}"""
def shell(body,on):
    nav="".join(f'<a class="{"on" if k==on else ""}" href="{u}">{t}</a>' for k,u,t in [("in","/ui","المدخلات"),("mix","/ui/mix","خليط الإنتاج"),("ops","/ui/ops","الجدولة والطواقم"),("ver","/ui/verify","التحقق بـcompute()")])
    return f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><style>{CSS}</style></head><body><header><b>qarar | مساعد القرار</b><nav>{nav}</nav></header><div class="w"><div class="warn">بيانات وهمية للتجربة فقط. مش من أي مصنع حقيقي.</div>{body}</div></body></html>'
def mixreq():
    return {"variables":[{"name":p[0],"lo":0,"hi":p[3]} for p in P],"objective":{"sense":"max","coef":[p[1]-p[2] for p in P]},
      "constraints":[{"name":"ساعات الاكسترودر","coef":[p[4] for p in P],"rhs":300},{"name":"الراتنج (طن)","coef":[p[5] for p in P],"rhs":140}],"scenarios":{"rhs_mult":[.9,1,1.1]}}
@ui.get("/ui")
def inp():
    rows="".join(f'<tr><td><input class="n" value="{p[0]}"></td>'+"".join(f'<td><input value="{v}"></td>' for v in p[1:])+"</tr>" for p in P)
    b=f'''<div class="card"><h2>1) المنتجات (استورد من إكسل أو اكتب)</h2><table><tr><th>المنتج</th><th>سعر البيع/طن</th><th>التكلفة/طن</th><th>أقصى طلب (طن)</th><th>ساعات اكسترودر/طن</th><th>راتنج/طن</th></tr>{rows}</table></div>
<div class="card"><h2>2) الموارد المتاحة هذا الشهر</h2><table><tr><th>المورد</th><th>المتاح</th></tr><tr><td>ساعات الاكسترودر</td><td><input value="300"></td></tr><tr><td>الراتنج (طن)</td><td><input value="140"></td></tr></table></div>
<div class="card"><h2>3) مصدر البيانات</h2><p>ملف إكسل (generic / Odoo / ركيز) أو JSON عبر الـAPI. التحقق: فحص مستقل، أو compute() لركيز.</p><a class="btn" href="/ui/mix">احسب أحسن خطة</a><a class="btn s" href="/ui/ops">الجدولة والطواقم</a><a class="btn s" href="/ui/verify">قرار التمويل بالتحقق</a></div>'''
    return shell(b,"in")
@ui.get("/ui/mix")
def mix():
    rq=mixreq();r=Q.solve(rq);r["verification"]=qa.default_verify(rq,r);c=r["candidate"];mx=max(P[i][3] for i in range(4));naive=sum((p[1]-p[2])*p[3]*min(300/sum(q[3]*q[4] for q in P),140/sum(q[3]*q[5] for q in P)) for p in P)
    bars="".join(f'<div style="display:grid;grid-template-columns:120px 1fr;gap:8px"><div>{k}</div><div class="bw"><div class="bar" style="width:{v/mx*100}%"></div><span>{v:.1f} طن</span></div></div>' for k,v in c.items())
    sc=r["metrics"]["scenario_objectives"];sp=r["shadow_prices"]
    b=f'''<div class="card"><h2>خليط الإنتاج الشهري الأمثل <span class="badge ok">{r["status"]}</span> <span class="badge ok">تحقق مستقل: {"نجح" if r["verification"]["ok"] else "فشل"}</span></h2>{bars}
<div class="kpi" style="margin-top:10px"><div class="k"><b>{naive:,.0f}</b>خطة تناسبية (ريال)</div><div class="k good"><b>{r["metrics"]["objective"]:,.0f}</b>الخطة المثلى (+{r["metrics"]["objective"]-naive:,.0f})</div><div class="k"><b>{sp[0]:,.0f}</b>قيمة ساعة اكسترودر زيادة</div><div class="k"><b>{sp[1]:,.0f}</b>قيمة طن راتنج زيادة</div></div></div>
<div class="card"><h2>لو الحدود اتغيرت ±10%</h2><div class="kpi">{"".join(f'<div class="k"><b>{v:,.0f}</b>الحدود x{k}</div>' for k,v in sc.items())}</div></div>'''
    return shell(b,"mix")
@ui.get("/ui/ops")
def ops():
    jobs=[("16","أحمر"),("25","أبيض"),("50","رمادي"),("63","أزرق"),("16","أبيض"),("50","رمادي")];dia={"16":0,"25":1,"50":2,"63":3}
    f=lambda a,b:(a[0]!=b[0])*(1.5+.5*abs(dia[a[0]]-dia[b[0]]))+(a[1]!=b[1])*.75
    s=Q.sequence(jobs,f);bt=Q.batch_size([55,45,60,38],[600,600,750,750],[60,60,55,55],[154,220,352,308],cap_run=60);cr=Q.crew([[44,41,52],[38,46,48],[45,43,40]])
    seq="".join(f'<td>{jobs[i][0]} مم {jobs[i][1]}</td>' for i in s["order"])
    nm=[p[0] for p in P]
    b=f'''<div class="card"><h2>ترتيب أوامر التشغيل <span class="badge ok">{s["status"]}</span></h2><table><tr>{seq}</tr></table>
<div class="kpi" style="margin-top:8px"><div class="k"><b>{s["fifo_hours"]:.2f} س</b>بترتيب الورود</div><div class="k good"><b>{s["hours"]:.2f} س</b>بالترتيب الأمثل</div></div></div>
<div class="card"><h2>حجم الدفعة (سقف 60 طن)</h2><table><tr><th>المنتج</th>{"".join(f"<th>{n}</th>" for n in nm)}</tr><tr><td>الدفعة (طن)</td>{"".join(f"<td>{x}</td>" for x in bt["batch"])}</tr></table><p>تكلفة تجهيز+تخزين شهريا: {bt["cost"]:,.0f} ريال</p></div>
<div class="card"><h2>توزيع الطواقم</h2><p>{"، ".join(f"الطاقم {'أبج'[a]} ← خط {k+1}" for a,k in cr["assign"])}</p><div class="kpi"><div class="k"><b>130</b>حسب الترتيب</div><div class="k good"><b>{cr["cost"]:.0f}</b>الأمثل</div></div></div>'''
    return shell(b,"ops")
@ui.get("/ui/verify")
def ver():
    req={"variables":[{"name":"lp","lo":0,"hi":.8},{"name":"ly","lo":3,"hi":10},{"name":"g","lo":0,"hi":2},{"name":"buf","lo":0,"hi":3e6}],"objective":{"sense":"max","coef":[-1,0,0,0]},"constraints":[{"coef":[1,1,1,0],"rhs":50}]}
    rows=""
    for name,lo in [("المرشح الأول: قرض 0%، 3 سنوات",3),("المرشح بعد قيد السنوات >= 5",5)]:
        r=dict(req);r["variables"]=[dict(v) for v in req["variables"]];r["variables"][1]["lo"]=lo;x=qa.run(r);c=x["candidate"];v=x["verification"]
        rows+=f'<tr><td>{name}</td><td>{c["lp"]:.2f}</td><td>{c["ly"]:.0f}</td><td>{c["g"]:.0f}</td><td><span class="badge {"ok" if v["ok"] else "no"}">{"مؤكد بـcompute()" if v["ok"] else "مرفوض"}</span></td><td>{x["status"]}</td><td style="font-size:11px">{v["note"]}</td></tr>'
    b=f'''<div class="card"><h2>قرار التمويل: نتيجة qarar بعد التحقق بمحرك الحساب</h2><div class="warn">محرك الحساب هنا نسخة وهمية (قاعدة: قرض <= 60% ومدة >= 5 سنوات) بنفس شكل endpoint ركيز. مش أرقام دراسة حقيقية.</div>
<table><tr><th>الحالة</th><th>نسبة القرض</th><th>السنوات</th><th>السماح</th><th>التحقق</th><th>حالة النتيجة</th><th>ملاحظة المحرك</th></tr>{rows}</table>
<p>القاعدة: أي مرشح ما يأكدهوش compute() ما يتعرضش كـ"أحسن". الرفض ده كان هيظهر للمستخدم كـ"غير مؤكد".</p></div>'''
    return shell(b,"ver")
if __name__=="__main__":
    threading.Thread(target=lambda:mock.run(port=8791),daemon=True).start()
    threading.Thread(target=lambda:vb2.app.run(port=8766),daemon=True).start();time.sleep(1);ui.run(port=8770)
