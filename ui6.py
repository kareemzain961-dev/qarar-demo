"""qarar v6 (v5 + data-quality Findings layer before solve: dq.py). Based on v5 enterprise demo (Operations/Actions/Analysis layout; constraints editor, action center, explainability, ROI vs baseline, Gantt, objective weights). Based on v4: (dummy data). python3 ui6.py -> http://127.0.0.1:8775/
Hierarchy file drives screens; hierarchical solve (per plant, rolled up); cross-entity compare with currency/unit conversion;
real login (demo passwords), scoped roles, SQLite multi-user state + hash-chained audit log; Arabic PDF report."""
import os,json,time,hashlib,sqlite3,threading,subprocess,tempfile,copy,html as H
import numpy as np
from flask import Flask,request,redirect,session,send_file
from werkzeug.security import generate_password_hash,check_password_hash
import engine6 as E, dq, qarar_lib as Q, app as qa
HERE=os.path.dirname(os.path.abspath(__file__));DB=os.environ.get("QARAR_DB",os.path.join(HERE,"qarar6.db"))
VER_PORT=8795;os.environ["VERIFY_URL"]="http://127.0.0.1:%d/verify"%VER_PORT
from flask import Flask as _F
mock=_F("engine")
@mock.post("/verify")
def _verify():
    if os.environ.get("QARAR_VERIFY_FAIL"): return {"ok":False,"note":"محرك التحقق رفض النتيجة (اختبار)"}
    j=request.get_json();req=j["request"];c=j.get("candidate") or {};x=[c[v["name"]] for v in req["variables"]]
    for v,xi in zip(req["variables"],x):
        if xi<v["lo"]-1e-3 or xi>v["hi"]+1e-3: return {"ok":False,"note":"حد متغير مخالف"}
    for k in req["constraints"]:
        if sum(a*b for a,b in zip(k["coef"],x))>k["rhs"]+1e-3: return {"ok":False,"note":"قيد مخالف: "+k.get("name","")}
    obj=sum(a*b for a,b in zip(req["objective"]["coef"],x))
    return {"ok":abs(obj-j["metrics"]["objective"])<=1e-5*max(1,abs(obj)),"note":"أعاد المحرك حساب الربح وكل القيود: متطابق"}
# ---------------- database ----------------
if os.environ.get("QARAR_RESET") and os.path.exists(DB): os.remove(DB)
db=sqlite3.connect(DB,check_same_thread=False);lk=threading.RLock()
db.executescript("""create table if not exists users(u text primary key,name text,role text,scope text,pw text);
create table if not exists kv(k text primary key,v text,ver integer);
create table if not exists appr(sid integer primary key,s text,by text,c text,h text,ts text);
create table if not exists audit(id integer primary key,ts text,user text,role text,action text,detail text,prev text,hash text);""")
SC0=[dict(n="الأساس",rm=1,dm=1,pm=1,cm=1,em=1,out="none"),dict(n="نقص الراتنج 15%",rm=.85,dm=1,pm=1,cm=1,em=1,out="none"),
     dict(n="طلب +20% وسعر -5%",rm=1,dm=1.2,pm=.95,cm=1,em=1,out="none"),dict(n="توقف مصنع جدة",rm=1,dm=1,pm=1,cm=1,em=1,out="PL3"),
     dict(n="نقص الطاقة 20%",rm=1,dm=1,pm=1,cm=1,em=.8,out="none")]
def seed():
    with lk:
        if not db.execute("select count(*) from users").fetchone()[0]:
            for u,n,r,s,p in [("admin","مدير النظام","admin","G","admin123"),("planner_all","سارة (مخطط المجموعة)","planner","G","plan123"),("planner_west","عمر (مخطط المنطقة الغربية)","planner","A2","west123"),
                              ("approver","خالد (معتمد)","approver","G","appr123"),("viewer","منى (مشاهد)","viewer","G","view123")]:
                db.execute("insert into users values(?,?,?,?,?)",(u,n,r,s,generate_password_hash(p)))
        if not db.execute("select count(*) from kv").fetchone()[0]:
            db.execute("insert into kv values('hier',?,1)",(open(os.path.join(HERE,"hierarchy.json")).read(),));db.execute("insert into kv values('scen',?,1)",(json.dumps(SC0),))
        db.execute("insert or ignore into kv values('w',?,1)",(json.dumps(dict(wp=1,ws=0,we=0)),));db.execute("insert or ignore into kv values('tgt',?,1)",(json.dumps(dict(util=85,serv=90)),))
        db.execute("insert or ignore into kv values('src',?,1)",(open(os.path.join(HERE,'sources.json')).read(),));db.execute("insert or ignore into kv values('dq',?,1)",('{}',))
        db.commit()
seed()
def kv(k):
    with lk: v,ver=db.execute("select v,ver from kv where k=?",(k,)).fetchone();return json.loads(v),ver
def kvset(k,obj,ver):
    with lk:
        cur=db.execute("update kv set v=?,ver=ver+1 where k=? and ver=?",(json.dumps(obj,ensure_ascii=False),k,ver));db.commit();return cur.rowcount==1
def log(user,role,action,detail=""):
    with lk:
        r=db.execute("select hash from audit order by id desc limit 1").fetchone();prev=r[0] if r else "0"*64
        ts=time.strftime("%Y-%m-%d %H:%M:%S");h=hashlib.sha256((prev+ts+user+role+action+detail).encode()).hexdigest()
        db.execute("insert into audit(ts,user,role,action,detail,prev,hash) values(?,?,?,?,?,?,?)",(ts,user,role,action,detail,prev,h));db.commit()
def chain_ok():
    prev="0"*64
    for ts,u,ro,a,d,p,h in db.execute("select ts,user,role,action,detail,prev,hash from audit order by id"):
        if p!=prev or hashlib.sha256((p+ts+u+ro+a+d).encode()).hexdigest()!=h: return False
        prev=h
    return True
# ---------------- solve + rollup ----------------
CACHE={}
def solve(i):
    h,hv=kv("hier");SRC,srv=kv("src");RS,rv=kv("dq");S,sv=kv("scen");W,wv=kv("w");sc=dict(S[i],w=W);key=(hv,sv,wv,srv,rv,i);fs=dq.run(h,SRC,W,RS);nb=dq.counts(fs)["block"];h=dq.effective(h,SRC,RS)
    if key in CACHE: return CACHE[key]
    if nb:
        CACHE[key]=dict(sc=sc,status="blocked by data findings (%d blocking), no solve"%nb,verified=False,ihash="blocked");return CACHE[key]
    m=E.build(h,sc);d=E.dw(m);mo=E.mono(m);req=None
    out=dict(sc=sc,ihash=hashlib.sha256(json.dumps([h,sc],sort_keys=True).encode()).hexdigest()[:10])
    if d is None: out["status"]="no feasible solution found";CACHE[key]=out;return out
    sites=m["sites"];names=[n for s in sites for n in s["names"]];xs=np.concatenate(d["X"]);cand=dict(zip(names,np.round(xs,6).tolist()))
    ct=np.concatenate([s["ct"] for s in sites]);N=len(xs);ub=np.concatenate([s["ub"] for s in sites]);c=np.concatenate([s["c"] for s in sites])
    cons=[];off=0
    for s in sites:
        for r in range(2):
            row=[0.0]*N
            for j in range(len(s["c"])): row[off+j]=float(s["A"][r][j])
            cons.append({"name":"ساعات %s خط%d"%(s["name"],r+1),"coef":row,"rhs":float(s["b"][r])})
        off+=len(s["c"])
    G=np.hstack([s["G"] for s in sites])
    for r,(k,res) in enumerate(m["rows"]): cons.append({"name":"%s %s"%(k,res),"coef":G[r].tolist(),"rhs":float(m["caps"][r])})
    req={"variables":[{"name":n,"lo":0,"hi":float(u)} for n,u in zip(names,ub)],"objective":{"sense":"max","coef":c.tolist()},"constraints":cons}
    res={"candidate":cand,"metrics":{"objective":float(c@xs)}};v=qa.verify(req,res)
    out.update(status="optimal found (hierarchical)" if v.get("ok") else "unverified, not shown as best",verified=bool(v.get("ok")),vnote=v.get("note"),
               profit=float(ct@xs),wobj=float(c@xs),nvar=int(N),mono_obj=mo[0],mono_t=mo[2],dw_t=d["time"],dw_it=d["iters"],gap=abs(mo[0]-float(c@xs))/max(1,abs(mo[0])))
    # per plant rollup
    pl={};off=0
    for s,x in zip(sites,d["X"]):
        pl[s["id"]]=dict(profit=float(s["ct"]@x),t=float(x.sum()),use=(s["G"]@x).tolist(),hours=(s["A"]@x).tolist(),hmax=s["b"].tolist(),plan=[(s["names"][j],float(x[j])) for j in range(len(x)) if x[j]>.05])
    hu=sum(float(p["hours"][0]+p["hours"][1]) for p in pl.values());hc=sum(sum(p["hmax"]) for p in pl.values());tn=sum(p["t"] for p in pl.values());dt=sum(p["demand"] for p in h["products"])*sc["dm"]
    out.update(tonnes=tn,util=100*hu/hc if hc else 0,svc=100*tn/dt if dt else 0,gantt={s["id"]:[(s["names"][j],float(x[j])) for j in range(len(x)) if x[j]>.05] for s,x in zip(sites,d["X"])})
    out["plants"]=pl;out["rows"]=[list(r) for r in m["rows"]];out["caps"]=m["caps"].tolist()
    out["use"]=[float(sum(p["use"][r] for p in pl.values())) for r in range(len(m["rows"]))]
    CACHE[key]=out;return out
def tree_info(h):
    """node -> {name,level,plants:[ids]} for rollups"""
    info={}
    def walk(n):
        ids=[n["id"]] if n["level"]=="plant" else [i for c in n.get("children",[]) for i in walk(c)]
        info[n["id"]]=dict(n=n,plants=ids);return ids
    walk(h["tree"]);return info
def node_vals(h,r,nid,info):
    P=[r["plants"][i] for i in info[nid]["plants"]];n=info[nid]["n"];pr=sum(p["profit"] for p in P);t=sum(p["t"] for p in P)
    loc=None
    if n["level"]=="plant":
        loc=dict(cur=n["cur"],unit=n["unit"],profit=pr/h["fx_to_SAR"][n["cur"]],t=t/h["unit_to_t"][n["unit"]])
    return dict(profit=pr,t=t,loc=loc)
def appr(i,r):
    with lk: a=db.execute("select s,by,c,h from appr where sid=?",(i,)).fetchone()
    if not a: return ("بانتظار الاعتماد","wait",None)
    if a[3]!=r["ihash"]: return ("اعتماد قديم (المدخلات اتغيرت)","stale",a)
    return (("معتمد" if a[0]=="ok" else "مرفوض")+" ("+a[1]+")","ok" if a[0]=="ok" else "no",a)
def num(x,d=0.0):
    try:
        v=float(str(x).replace(",","."));return v if v==v else d
    except: return d
f0=lambda x:"{:,.0f}".format(x)
RES_AR={"energy":"طاقة","resin":"راتنج","cooling":"تبريد","demand":"طلب السوق"}
def rlabel(h,k):
    nm={n["id"]:n["name"] for n,_ in E.nodes(h)};nm.update({p["id"]:p["name"] for p in h["products"]})
    if k[0]=="demand": return "طلب السوق: "+nm.get(k[1],k[1])
    return "%s: %s"%(RES_AR.get(k[1],k[1]),nm.get(k[0],k[0]))
# ---------------- web ----------------
CSS=open(os.path.join(HERE,"style6.css")).read() if os.path.exists(os.path.join(HERE,"style6.css")) else ""
app=Flask("ui6");app.secret_key="qarar-demo-key-not-for-production"
ROLE_AR={"planner":"مخطط","approver":"معتمد","viewer":"مشاهد","admin":"مدير"}
NAV=[("المنصة",[("/","الرئيسية")]),("العمليات",[("/schedule","الخطة والجدول (Gantt)"),("/hier","الهرم والمدخلات"),("/compare","مقارنة السيناريوهات")]),
     ("الإجراءات",[("/actions","مركز الإجراءات"),("/constraints","القيود والأهداف"),("/tradeoff","أوزان الأهداف")]),
     ("البيانات",[("/findings","نتائج فحص البيانات"),("/sources","المصادر")]),("التحليل",[("/explain","التفسير"),("/roi","العائد مقابل خط الأساس"),("/solver","الحل الهرمي والقياس"),("/audit","سجل التدقيق"),("/report","التقرير الإداري")]),("",[])]
TITLES={p:t for g,its in NAV for p,t in its};TITLES["/approvals"]="الاعتماد"
def cur():
    u=session.get("u")
    if os.environ.get("QARAR_DEMO_QS") and request.args.get("as"): u=request.args.get("as")
    if not u: return None
    with lk: r=db.execute("select u,name,role,scope from users where u=?",(u,)).fetchone()
    return dict(u=r[0],name=r[1],role=r[2],scope=r[3]) if r else None
def pending_count():
    S,_=kv("scen");n=0
    for i in range(len(S)):
        r=solve(i)
        if "plants" not in r or not r.get("verified"): n+=1;continue
        if appr(i,r)[1] in ("wait","stale"): n+=1
    return n
def page(body,on,msg="",user=None):
    u=user or cur();pc=pending_count();qs="?as="+u["u"] if (u and os.environ.get("QARAR_DEMO_QS") and request.args.get("as")) else ""
    nav=""
    for g,items in NAV:
        nav+='<div class="g">%s</div>'%g
        for p,t in items:
            bd='<span class="nb">%d</span>'%pc if p=="/actions" and pc else ""
            if p=="/findings":
                _c=dq.counts(dq.run(*[kv("hier")[0],kv("src")[0],kv("w")[0],kv("dq")[0]]));bd='<span class="nb" style="background:#c27d18">%d</span>'%(_c["warn"]+_c["block"]) if _c["warn"]+_c["block"] else ""
            nav+='<a class="%s" href="%s">%s%s</a>'%("on" if p==on else "",p,t,bd)
    m='<div class="err">%s</div>'%msg if msg else ""
    return '<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>qarar</title><style>%s</style></head><body><div class="ov" onclick="document.body.classList.remove(&quot;mo&quot;)"></div><aside><div class="logo">qarar<small>مساعد القرار للمؤسسات (v6)</small></div>%s</aside><main><header><button class="mb" onclick="document.body.classList.toggle(&quot;mo&quot;)" aria-label="القائمة">&#9776;</button><b>%s</b><span>%s <span class="badge">%s</span> <a href="/logout">خروج</a></span></header><div class="w"><div class="warn">نسخة تجريبية ببيانات وهمية. محرك التحقق نسخة وهمية بدل compute() الحقيقي.</div>%s%s</div></main><script>if(location.search.indexOf("menu=1")>-1)document.body.classList.add("mo")</script></body></html>'%(CSS,nav,TITLES.get(on,""),H.escape(u["name"]) if u else "",ROLE_AR[u["role"]] if u else "",m,body)
def need():
    u=cur()
    return u
def deny(act):
    u=cur();log(u["u"],u["role"],"رفض صلاحية",act);return page("<div class='card'>ليس لديك صلاحية لهذا الإجراء.</div>","/","الصلاحية لا تسمح بـ"+act)
@app.route("/login",methods=["GET","POST"])
def login():
    msg=""
    if request.method=="POST":
        with lk: r=db.execute("select u,role,pw from users where u=?",(request.form.get("u",""),)).fetchone()
        if r and check_password_hash(r[2],request.form.get("p","")):
            session["u"]=r[0];log(r[0],r[1],"تسجيل دخول","");return redirect("/")
        log(request.form.get("u","?")[:30],"-","محاولة دخول فاشلة","");msg="بيانات الدخول غير صحيحة"
    demo="".join("<tr><td dir='ltr'>%s</td><td dir='ltr'>%s</td><td>%s</td></tr>"%(a,b,c) for a,b,c in [("admin","admin123","مدير"),("planner_all","plan123","مخطط المجموعة"),("planner_west","west123","مخطط المنطقة الغربية"),("approver","appr123","معتمد"),("viewer","view123","مشاهد")])
    err='<div class="lerr">%s</div>'%msg if msg else ""
    return LOGIN_HTML%(err,demo)
LOGIN_HTML='''<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>qarar | تسجيل الدخول</title><style>
*{box-sizing:border-box}html,body{height:100%%;margin:0}
body{font-family:'Noto Kufi Arabic',sans-serif;background:#0f1113;color:#e3e6e9;display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative}
.bg{position:fixed;inset:0;z-index:0;overflow:hidden}
.glow{position:absolute;border-radius:50%%;filter:blur(90px);opacity:.55}
.g1{width:560px;height:560px;background:#0f6b58;top:-160px;left:-120px}.g2{width:520px;height:520px;background:#1c3f78;bottom:-180px;right:-100px}.g3{width:300px;height:300px;background:#6b3fa0;top:55%%;left:58%%;opacity:.25}
.grid{position:absolute;inset:0;background-image:linear-gradient(#ffffff08 1px,transparent 1px),linear-gradient(90deg,#ffffff08 1px,transparent 1px);background-size:56px 56px;-webkit-mask-image:radial-gradient(circle at center,#000 20%%,transparent 75%%);mask-image:radial-gradient(circle at center,#000 20%%,transparent 75%%)}
svg.sh{position:absolute;inset:0;width:100%%;height:100%%}
.card{position:relative;z-index:2;width:400px;max-width:92vw;background:#181b1ee6;border:1px solid #2f353b;border-radius:18px;padding:30px 30px 22px;box-shadow:0 30px 80px #000a,0 0 0 1px #3dd6b522,0 0 60px #3dd6b514;backdrop-filter:blur(8px)}
.logo{display:flex;align-items:center;gap:10px;justify-content:center;margin-bottom:4px}.logo b{font-size:26px;color:#fff;letter-spacing:.5px}
.sub{text-align:center;color:#8e99a3;font-size:12.5px;margin-bottom:22px}
label{display:block;font-size:12px;color:#9aa5ae;margin:12px 0 5px}
input{width:100%%;padding:11px 13px;border-radius:10px;border:1px solid #3a4148;background:#101215;color:#fff;font-family:inherit;font-size:14px;outline:0;text-align:right}
input:focus{border-color:#3dd6b5;box-shadow:0 0 0 3px #3dd6b522}
button{width:100%%;margin-top:20px;padding:12px;border:0;border-radius:10px;background:linear-gradient(135deg,#1f9d80,#2bb59a);color:#fff;font-family:inherit;font-size:15px;font-weight:700;cursor:pointer}
button:hover{filter:brightness(1.1)}
.lerr{background:#3d2220;border:1px solid #8a3b34;color:#f3b4ad;padding:8px 12px;border-radius:9px;margin-bottom:6px;font-size:13px}
.demo{margin-top:18px;border-top:1px solid #2c3035;padding-top:10px;font-size:11px;color:#7d8791}.demo summary{cursor:pointer;color:#9aa5ae}
.demo table{width:100%%;border-collapse:collapse;margin-top:6px}.demo td{padding:2px 4px;text-align:right}
.note{text-align:center;color:#6c7680;font-size:11px;margin-top:12px}
</style></head><body>
<div class="bg"><div class="glow g1"></div><div class="glow g2"></div><div class="glow g3"></div><div class="grid"></div>
<svg class="sh" viewBox="0 0 1400 800" preserveAspectRatio="xMidYMid slice" fill="none">
<defs><linearGradient id="a" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#3dd6b5"/><stop offset="1" stop-color="#2f7fd0"/></linearGradient><linearGradient id="b" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stop-color="#a357c9"/><stop offset="1" stop-color="#3dd6b5"/></linearGradient></defs>
<g stroke="url(#a)" stroke-width="1.6" opacity=".75"><polygon points="190,150 260,110 330,150 330,230 260,270 190,230"/><polygon points="215,165 260,140 305,165 305,215 260,240 215,215" opacity=".6"/><circle cx="260" cy="190" r="150" opacity=".25"/><circle cx="260" cy="190" r="230" opacity=".15"/></g>
<g stroke="url(#b)" stroke-width="1.6" opacity=".7"><polygon points="1090,520 1180,468 1270,520 1270,624 1180,676 1090,624"/><polygon points="1120,538 1180,503 1240,538 1240,606 1180,641 1120,606" opacity=".6"/><circle cx="1180" cy="572" r="190" opacity=".22"/><circle cx="1180" cy="572" r="290" opacity=".12"/></g>
<g stroke="#ffffff22" stroke-width="1.2"><path d="M0 640 L360 640 L430 710 L700 710"/><path d="M1400 160 L1060 160 L990 90 L820 90"/><path d="M120 420 L120 520 L200 600"/><path d="M1290 330 L1290 250 L1210 170"/></g>
<g fill="#3dd6b5" opacity=".85"><circle cx="700" cy="710" r="4"/><circle cx="820" cy="90" r="4"/><circle cx="200" cy="600" r="4"/><circle cx="1210" cy="170" r="4"/></g>
<g fill="url(#a)" opacity=".28"><rect x="1010" y="70" width="70" height="70" rx="12" transform="rotate(18 1045 105)"/><rect x="300" y="590" width="54" height="54" rx="10" transform="rotate(-14 327 617)"/></g>
<g stroke="#e8573d" stroke-width="2" opacity=".6"><path d="M470 80 l24 -14 l24 14 l0 28 l-24 14 l-24 -14 z"/></g>
</svg></div>
<form class="card" method="post"><div class="logo"><svg width="30" height="30" viewBox="0 0 30 30"><polygon points="15,2 27,9 27,21 15,28 3,21 3,9" fill="none" stroke="#3dd6b5" stroke-width="2"/><polygon points="15,9 21,12.5 21,17.5 15,21 9,17.5 9,12.5" fill="#3dd6b5"/></svg><b>qarar</b></div>
<div class="sub">مساعد القرار للمؤسسات | تسجيل الدخول</div>%s
<label for="u">اسم المستخدم</label><input id="u" name="u" autocomplete="username" autofocus>
<label for="p">كلمة المرور</label><input id="p" name="p" type="password" autocomplete="current-password">
<button>دخول</button>
<details class="demo"><summary>حسابات تجريبية (نسخة ديمو)</summary><table>%s</table></details>
<div class="note">بيانات وهمية. لا SSO ولا HTTPS في هذه النسخة التجريبية.</div></form></body></html>'''
@app.get("/logout")
def logout():
    session.clear();return redirect("/login")
@app.before_request
def gate():
    if request.path in ("/login","/logout") or request.path.startswith("/static"): return
    if not cur(): return redirect("/login")
def bar(v,mx,color="#3a86c8",label=""):
    return '<div class="bw"><div class="bar" style="width:%d%%;background:%s"></div><span>%s</span></div>'%(0 if not mx else max(0,min(100,v/mx*100)),color,label)
@app.get("/")
def dash():
    h,hv=kv("hier");S,sv=kv("scen");i=int(request.args.get("s",0));r=solve(i);info=tree_info(h);nid=request.args.get("n","G")
    opts="".join('<option value="%d"%s>%s</option>'%(j,"selected" if j==i else "",s["n"]) for j,s in enumerate(S))
    if "plants" not in r: return page(dq_banner()+"<div class='card'><h2>%s</h2></div>"%r["status"],"/")
    ap=appr(i,r);V=node_vals(h,r,nid,info);n=info[nid]["n"]
    kids=n.get("children",[]);mx=max([node_vals(h,r,k["id"],info)["profit"] for k in kids] or [1])
    rows=""
    for k in kids:
        v=node_vals(h,r,k["id"],info);link='<a href="/?s=%d&n=%s">%s</a>'%(i,k["id"],k["name"]) if k["level"]!="plant" else k["name"]
        loc="%s %s | %s %s"%(f0(v["loc"]["profit"]),v["loc"]["cur"],f0(v["loc"]["t"]),v["loc"]["unit"]) if v["loc"] else "مختلط"
        rows+='<tr><td class="l">%s <span class="mono">%s</span></td><td>%s</td><td>%s</td><td style="width:30%%">%s</td><td>%s</td></tr>'%(link,{"bl":"قطاع","area":"منطقة","plant":"مصنع"}.get(k["level"],""),f0(v["profit"]),f0(v["t"]),bar(v["profit"],mx,"#3a86c8",""),loc)
    trail="";cur_n=nid
    def path(x,tn,acc):
        if tn["id"]==x: return acc+[tn]
        for c in tn.get("children",[]):
            p=path(x,c,acc+[tn])
            if p: return p
    pth=path(nid,h["tree"],[]) or [h["tree"]]
    trail=" ← ".join('<a href="/?s=%d&n=%s">%s</a>'%(i,x["id"],x["name"]) for x in reversed(pth))
    plan=""
    if n["level"]=="plant":
        p=r["plants"][nid];plan="<div class='card'><h2>خطة %s (خط / منتج بالطن)</h2><table>%s</table><p>ساعات: خط1 %.0f من %.0f، خط2 %.0f من %.0f</p></div>"%(n["name"],"".join("<tr><td class='l'>%s</td><td>%.1f</td></tr>"%(a.split("|",1)[1],b) for a,b in p["plan"]),p["hours"][0],p["hmax"][0],p["hours"][1],p["hmax"][1])
    cs=r["verified"]
    use="".join("<tr><td class='l'>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"%(rlabel(h,k),f0(u),f0(c),"<span class='badge no'>مستنفد</span>" if u>=c-1e-6 else "<span class='badge ok'>متاح</span>") for k,u,c in zip(r["rows"],r["use"],r["caps"]) if k[0]!="demand" or True)
    b='''<form method="get" class="card" style="display:flex;gap:10px;align-items:center"><input type="hidden" name="n" value="%s">السيناريو: <select name="s" onchange="this.form.submit()">%s</select><span class="badge %s">%s</span><span class="badge %s">%s</span><span class="badge">%s</span><span class="mono">نسخة %s</span></form>
<div class="card" style="padding:8px 16px">المسار: %s</div>
<div class="card"><h2>الكيانات تحت %s</h2><table><tr><th class="l">الكيان</th><th>الربح (ريال)</th><th>الإنتاج (طن)</th><th></th><th>بالعملة/الوحدة المحلية</th></tr>%s</table></div>%s
<div class="card"><h2>الموارد المشتركة (جميع المستويات)</h2><table><tr><th class="l">المورد</th><th>المستخدم</th><th>السقف</th><th>الحالة</th></tr>%s</table></div>'''%(nid,opts,"ok" if cs else "no","مؤكد بمحرك الحساب" if cs else "غير مؤكد",ap[1],ap[0],r["status"],r["ihash"],trail,"%s"%n["name"],rows,plan,use)
    return page(dq_banner()+run_panel(r)+kpi_html(i,r)+b,"/")
def scope_ok(u,plant_id,h):
    if u["role"]=="admin" or u["scope"]=="G": return True
    info=tree_info(h);return plant_id in info.get(u["scope"],{"plants":[]})["plants"]
@app.get("/hier")
def hier():
    u=cur();h,hv=kv("hier");info=tree_info(h);lines=[]
    def rows(n,d):
        out=""
        pad="&nbsp;"*6*d
        if n["level"]=="plant":
            ed=u["role"] in ("planner","admin") and scope_ok(u,n["id"],h);dis="" if ed else "disabled"
            out+='<tr><td class="l">%s<b>%s</b></td><td>مصنع</td><td>%s</td><td>%s</td><td><input name="%s_c" value="%s" %s></td><td><input name="%s_f" value="%s" %s></td><td><input name="%s_h0" value="%s" %s> <input name="%s_h1" value="%s" %s></td></tr>'%(pad,n["name"],n["cur"],n["unit"],n["id"],n["cost_mult"],dis,n["id"],n["freight"],dis,n["id"],n["lines"][0],dis,n["id"],n["lines"][1],dis)
        else:
            caps="، ".join("%s=%s"%(k,v) for k,v in n.get("caps",{}).items())
            out+='<tr style="background:#2a2e33"><td class="l">%s<b>%s</b></td><td>%s</td><td colspan=5 class="l">سقف: %s</td></tr>'%(pad,n["name"],{"group":"مجموعة","bl":"قطاع","area":"منطقة"}[n["level"]],caps)
            for c in n.get("children",[]): out+=rows(c,d+1)
        return out
    can=u["role"] in ("planner","admin")
    adm='<div class="card"><h2>ملف الهرم (JSON) <span class="badge">للمدير فقط</span></h2><form method="post" action="/hier/json"><input type="hidden" name="ver" value="%d"><textarea name="j" style="width:100%%;height:180px;direction:ltr;font-family:monospace;font-size:11px">%s</textarea><br><button class="btn">تحقق واحفظ الملف</button></form><p>أضف أو احذف قطاع/منطقة/مصنع/منتج هنا وكل الشاشات تتغير. يتم التحقق من الهيكل قبل الحفظ.</p></div>'%(hv,H.escape(json.dumps(h,ensure_ascii=False,indent=1))) if u["role"]=="admin" else ""
    b='<form method="post" action="/hier/save"><input type="hidden" name="ver" value="%d"><div class="card"><h2>الهرم: المجموعة ← القطاع ← المنطقة ← المصنع ← الخط (النسخة %d)</h2><table><tr><th class="l">الكيان</th><th>المستوى</th><th>العملة</th><th>الوحدة</th><th>معامل التكلفة</th><th>شحن/وحدة محلية</th><th>ساعات خط1 / خط2</th></tr>%s</table><p>نطاقك: <b>%s</b>. %s</p>%s</div></form>%s'%(hv,hv,rows(h["tree"],0),u["scope"],"فقط المصانع داخل نطاقك قابلة للتعديل." if can else "عرض فقط.","<button class=btn>احفظ</button>" if can else "",adm)
    return page(b,"/hier")
@app.post("/hier/save")
def hsave():
    u=cur()
    if u["role"] not in ("planner","admin"): return deny("تعديل المدخلات")
    h,hv=kv("hier")
    if int(request.form.get("ver",0))!=hv: return page("<div class='card'>تم تعديل الهرم من مستخدم آخر. حدّث الصفحة وأعد التعديل.</div>","/hier","تعارض نسخ")
    ch=[];blocked=[]
    for n,par in E.nodes(h):
        if n["level"]!="plant": continue
        f=request.form;new=dict(cost_mult=num(f.get(n["id"]+"_c"),n["cost_mult"]),freight=num(f.get(n["id"]+"_f"),n["freight"]),lines=[num(f.get(n["id"]+"_h0"),n["lines"][0]),num(f.get(n["id"]+"_h1"),n["lines"][1])])
        if any(new[k]!=n[k] for k in new):
            if not scope_ok(u,n["id"],h): blocked.append(n["name"]);continue
            ch.append("%s: %s"%(n["name"],"،".join("%s %s→%s"%(k,n[k],new[k]) for k in new if new[k]!=n[k])));n.update(new)
    if blocked: log(u["u"],u["role"],"رفض صلاحية","تعديل خارج النطاق: "+"، ".join(blocked))
    if ch:
        if not kvset("hier",h,hv): return page("<div class='card'>تعارض نسخ</div>","/hier","تعارض نسخ")
        log(u["u"],u["role"],"تعديل مدخلات","؛ ".join(ch))
    return redirect("/hier" if not blocked else "/hier?blocked=1")
def validate(h):
    ids=set();pids={p["id"] for p in h["products"]}
    def walk(n,lv):
        assert n["id"] not in ids,"معرّف مكرر "+n["id"];ids.add(n["id"]);assert n["level"]==lv[0],"مستوى غير صحيح عند "+n["id"]
        if n["level"]=="plant":
            assert n["cur"] in h["fx_to_SAR"] and n["unit"] in h["unit_to_t"],"عملة أو وحدة غير معرفة في "+n["id"];assert len(n["lines"])==2 and all(set(n.get("no2",[]))<=pids for _ in [0])
        else:
            assert n.get("children"),"بدون أبناء: "+n["id"]
            for c in n["children"]: walk(c,lv[1:])
    walk(h["tree"],["group","bl","area","plant"])
    for bl in h["tree"]["children"]: assert any(p["bl"]==bl["bl"] for p in h["products"]),"قطاع بلا منتجات"
@app.post("/hier/json")
def hjson():
    u=cur()
    if u["role"]!="admin": return deny("تعديل ملف الهرم")
    h,hv=kv("hier")
    try:
        new=json.loads(request.form["j"]);validate(new)
    except Exception as e: log(u["u"],u["role"],"ملف هرم مرفوض",str(e)[:100]);return page("<div class='card'>الملف مرفوض.</div>","/hier","الملف مرفوض: "+H.escape(str(e)[:150]))
    if not kvset("hier",new,int(request.form.get("ver",0))): return page("<div class='card'>تعارض نسخ</div>","/hier","تعارض نسخ")
    log(u["u"],u["role"],"تعديل ملف الهرم","%d مصنع، %d منتج"%(len(E.plants(new)),len(new["products"])));return redirect("/hier")
@app.get("/compare")
def compare():
    u=cur();h,hv=kv("hier");S,sv=kv("scen");info=tree_info(h);lvl=request.args.get("l","bl");basis=request.args.get("b","sar")
    R=[solve(i) for i in range(len(S))];ok=[("plants" in r) for r in R]
    ents=[n for n,par in E.nodes(h) if n["level"]==lvl]
    th="".join("<th>%s</th>"%s["n"] for s in S)
    def cell(n,r):
        if "plants" not in r: return "-"
        v=node_vals(h,r,n["id"],info)
        if basis=="loc" and v["loc"]: return "%s %s<br><span class='mono'>%s %s</span>"%(f0(v["loc"]["profit"]),v["loc"]["cur"],f0(v["loc"]["t"]),v["loc"]["unit"])
        return "%s<br><span class='mono'>%s t</span>"%(f0(v["profit"]),f0(v["t"]))
    body="".join("<tr><td class='l'><b>%s</b></td>"%n["name"]+"".join("<td>%s</td>"%cell(n,r) for r in R)+"</tr>" for n in ents)
    tot="<tr style='background:#2a2e33'><td class='l'><b>إجمالي المجموعة (ريال)</b></td>"+"".join("<td><b>%s</b></td>"%(f0(r["profit"]) if "plants" in r else "-") for r in R)+"</tr>"
    dif="<tr><td class='l'>الفرق عن الأساس</td>"+"".join("<td>%s</td>"%("-" if i==0 or not ok[i] else "%+s (%+.1f%%)"%(f0(R[i]["profit"]-R[0]["profit"]),(R[i]["profit"]/R[0]["profit"]-1)*100)) for i in range(len(S)))+"</tr>"
    ver="<tr><td class='l'>التحقق</td>"+"".join("<td><span class='badge %s'>%s</span></td>"%("ok" if r.get("verified") else "no","مؤكد" if r.get("verified") else "غير مؤكد") for r in R)+"</tr>"
    ap="<tr><td class='l'>الاعتماد</td>"+"".join("<td><span class='badge %s'>%s</span></td>"%(appr(i,r)[1],appr(i,r)[0]) for i,r in enumerate(R))+"</tr>"
    sel="".join("<option value='%s'%s>%s</option>"%(k,"selected" if k==lvl else "",t) for k,t in [("bl","القطاعات"),("area","المناطق"),("plant","المصانع")])
    sb="".join("<option value='%s'%s>%s</option>"%(k,"selected" if k==basis else "",t) for k,t in [("sar","ريال وطن (موحّد)"),("loc","عملة ووحدة كل مصنع (المصانع فقط)")])
    fx="، ".join("1 %s = %s ريال"%(k,v) for k,v in h["fx_to_SAR"].items() if k!="SAR");un="، ".join("1 %s = %s طن"%(k,v) for k,v in h["unit_to_t"].items() if k!="t")
    can=u["role"] in ("planner","admin")
    def opt(s):
        o="<option value='none'>لا يوجد</option>"
        for p,_ in E.plants(h): o+="<option value='%s'%s>%s</option>"%(p["id"]," selected" if s["out"]==p["id"] else "",p["name"])
        return o
    dis="" if can else "disabled"
    sf="".join("<tr><td><input class='n' name='n%d' value='%s' %s></td>%s<td><select name='out%d' %s>%s</select></td></tr>"%(i,s["n"],dis,"".join("<td><input name='%s%d' value='%s' %s></td>"%(k,i,s[k],dis) for k in ("rm","dm","pm","cm","em")),i,dis,opt(s)) for i,s in enumerate(S))
    b='''<form method="get" class="card" style="display:flex;gap:12px;align-items:center">المستوى: <select name="l" onchange="this.form.submit()">%s</select> العرض: <select name="b" onchange="this.form.submit()">%s</select></form>
<div class="card"><h2>مقارنة الكيانات عبر السيناريوهات</h2><table><tr><th class="l">الكيان</th>%s</tr>%s%s%s%s%s</table><p style="font-size:12px">أسعار التحويل (تجريبية): %s | %s</p></div>
<form method="post" action="/compare/save" class="card"><input type="hidden" name="ver" value="%d"><h2>تعريف السيناريوهات (معاملات ضرب)</h2><table><tr><th>الاسم</th><th>الراتنج ×</th><th>الطلب ×</th><th>السعر ×</th><th>التكلفة ×</th><th>الطاقة ×</th><th>مصنع متوقف</th></tr>%s</table><p>%s</p></form>'''%(sel,sb,th,body,tot,dif,ver,ap,fx,un,sv,sf,"<button class=btn>احفظ وأعد الحساب</button>" if can else "للعرض فقط")
    return page(b,"/compare")
@app.post("/compare/save")
def csave():
    u=cur()
    if u["role"] not in ("planner","admin"): return deny("تعديل السيناريوهات")
    if u["scope"]!="G" and u["role"]!="admin": return deny("تعديل السيناريوهات (نطاقك ليس المجموعة)")
    S,sv=kv("scen");f=request.form;ch=[]
    for i,s in enumerate(S):
        n=dict(n=f.get("n%d"%i,s["n"]),out=f.get("out%d"%i,s["out"]));
        for k in ("rm","dm","pm","cm","em"): n[k]=num(f.get("%s%d"%(k,i)),s[k])
        d=["%s:%s→%s"%(k,s[k],n[k]) for k in n if n[k]!=s[k]]
        if d: ch.append("%s: %s"%(s["n"],"،".join(d)));S[i]=n
    if int(f.get("ver",0))!=sv or not kvset("scen",S,sv): return page("<div class='card'>تعارض نسخ</div>","/compare","تعارض نسخ: مستخدم آخر عدّل السيناريوهات")
    log(u["u"],u["role"],"تعديل سيناريوهات","؛ ".join(ch) or "بدون تغيير");return redirect("/compare")
@app.get("/approvals")
def approvals():
    u=cur();S,sv=kv("scen");rows=""
    for i,s in enumerate(S):
        r=solve(i)
        if "plants" not in r: rows+="<tr><td class='l'>%s</td><td colspan=5>%s</td></tr>"%(s["n"],r["status"]);continue
        a=appr(i,r);can=u["role"] in ("approver","admin") and r["verified"]
        act='<form method="post" action="/approve" style="display:flex;gap:6px;justify-content:center"><input type="hidden" name="i" value="%d"><input class="n" name="c" placeholder="ملاحظة" style="width:150px"><button class="btn" name="d" value="ok">اعتماد</button><button class="btn r" name="d" value="no">رفض</button></form>'%i if can else ("لا يمكن اعتماد نتيجة غير مؤكدة" if u["role"] in ("approver","admin") else "للمعتمد فقط")
        rows+="<tr><td class='l'>%s</td><td>%s</td><td><span class='badge %s'>%s</span></td><td>%s</td><td class='mono'>%s</td><td>%s</td></tr>"%(s["n"],f0(r["profit"]),a[1],a[0],H.escape(a[2][2]) if a[2] else "",r["ihash"],act)
    return page("<div class='card'><h2>اعتماد الخطط</h2><p>أي تعديل في الهرم أو السيناريو يجعل الاعتماد السابق «قديم». لا يُعتمد إلا ما أكده محرك الحساب.</p><table><tr><th class='l'>السيناريو</th><th>الربح</th><th>الحالة</th><th>ملاحظة</th><th>نسخة</th><th>إجراء</th></tr>%s</table></div>"%rows,"/approvals")
@app.post("/approve")
def approve():
    u=cur()
    if u["role"] not in ("approver","admin"): return deny("الاعتماد")
    i=int(request.form["i"]);r=solve(i);S,_=kv("scen")
    if not r.get("verified"): log(u["u"],u["role"],"محاولة اعتماد غير مؤكد",S[i]["n"]);return redirect("/approvals")
    d=request.form.get("d");c=request.form.get("c","")
    with lk: db.execute("insert or replace into appr values(?,?,?,?,?,?)",(i,d,u["name"].split(" (")[0],c,r["ihash"],time.strftime("%Y-%m-%d %H:%M:%S")));db.commit()
    log(u["u"],u["role"],"اعتماد خطة" if d=="ok" else "رفض خطة","%s | ربح %s | نسخة %s | %s"%(S[i]["n"],f0(r["profit"]),r["ihash"],c));nx=request.form.get("next","/approvals");return redirect(nx if nx.startswith("/") and not nx.startswith("//") else "/approvals")
@app.get("/solver")
def solver():
    u=cur();B=json.load(open(os.path.join(HERE,"bench4.json"))) if os.path.exists(os.path.join(HERE,"bench4.json")) else []
    r=solve(0)
    rows="".join("<tr><td>%d</td><td>%d</td><td>%d</td><td>%.3f</td><td>%.2f</td><td>%d</td><td>%.0e</td></tr>"%(b["plants"],b["vars"],b["rows"],b["mono_s"],b["dw_s"],b["iters"],b["gap"]) for b in B)
    b='''<div class="card"><h2>الحل الهرمي: كل مصنع يُحل لوحده ثم يُجمّع</h2><p>كل مصنع مسألة صغيرة مستقلة، والمجموعة تنسّق عبر أسعار للموارد المشتركة (طاقة المجموعة، راتنج القطاع، تبريد المنطقة، طلب السوق) بطريقة Dantzig-Wolfe، ثم الخطة المجمعة تتراجع بالمحرك المستقل.</p>
<div class="kpi"><div class="k"><b>%s</b>ربح الأساس (هرمي)</div><div class="k"><b>%s</b>ربح الحل الموحّد</div><div class="k good"><b>%.1e</b>فرق نسبي</div><div class="k"><b>%d</b>جولات التنسيق</div></div></div>
<div class="card"><h2>قياس على بيانات اصطناعية (نواتين)</h2><table><tr><th>مصانع</th><th>متغيرات</th><th>قيود مشتركة</th><th>الموحّد (ث)</th><th>الهرمي (ث)</th><th>جولات</th><th>فرق</th></tr>%s</table>
<p>الصدق: الحل الموحّد أسرع بكثير على جهاز واحد. فايدة الهرمي ليست السرعة هنا، بل إن كل مصنع يُحل لوحده (ممكن بالتوازي أو داخل بيانات المصنع) وإن الأرقام تتجمع بالتسلسل الإداري. ما اتجرب على أجهزة متعددة.</p></div>'''%(f0(r["wobj"]),f0(r["mono_obj"]),r["gap"],r["dw_it"],rows)
    return page(b,"/solver")
@app.get("/audit")
def audit():
    u=cur()
    if u["role"] not in ("approver","admin"): return deny("عرض سجل التدقيق")
    rows=db.execute("select id,ts,user,role,action,detail,hash from audit order by id desc limit 60").fetchall();ok=chain_ok()
    t="".join("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='l' style='font-size:12px'>%s</td><td class='mono'>%s</td></tr>"%(a,ts,us,ROLE_AR.get(rl,rl),ac,H.escape(d),h[:10]) for a,ts,us,rl,ac,d,h in rows)
    return page("<div class='card'><h2>سجل التدقيق <span class='badge %s'>%s</span></h2><p>مخزن في قاعدة البيانات ومربوط بسلسلة SHA-256. يكشف العبث داخل القاعدة فقط.</p><table><tr><th>#</th><th>الوقت</th><th>المستخدم</th><th>الدور</th><th>الإجراء</th><th class='l'>التفاصيل</th><th>البصمة</th></tr>%s</table></div>"%("ok" if ok else "no","السلسلة سليمة" if ok else "تم العبث بالسجل",t),"/audit")
def _report_html():
    h,hv=kv("hier");S,sv=kv("scen");info=tree_info(h);R=[solve(i) for i in range(len(S))]
    th="".join("<th>%s</th>"%s["n"] for s in S)
    rows="".join("<tr><td style='text-align:right'>%s</td>"%n["name"]+"".join("<td>%s</td>"%(f0(node_vals(h,r,n["id"],info)["profit"]) if "plants" in r else "-") for r in R)+"</tr>" for n,_ in E.nodes(h) if n["level"] in ("bl",))
    tot="<tr><td style='text-align:right'><b>المجموعة</b></td>"+"".join("<td><b>%s</b></td>"%(f0(r["profit"]) if "plants" in r else "-") for r in R)+"</tr>"
    dif="<tr><td style='text-align:right'>الفرق عن الأساس</td>"+"".join("<td>%s</td>"%("-" if i==0 else f0(R[i]["profit"]-R[0]["profit"])) for i in range(len(S)))+"</tr>"
    st="<tr><td style='text-align:right'>التحقق / الاعتماد</td>"+"".join("<td>%s<br>%s</td>"%("مؤكد" if r.get("verified") else "غير مؤكد",appr(i,r)[0]) for i,r in enumerate(R))+"</tr>"
    b=R[0];pl="".join("<tr><td style='text-align:right'>%s</td><td>%s</td><td>%s %s</td><td>%s %s</td></tr>"%(n["name"],f0(b["plants"][n["id"]]["profit"]),f0(b["plants"][n["id"]]["profit"]/h["fx_to_SAR"][n["cur"]]),n["cur"],f0(b["plants"][n["id"]]["t"]/h["unit_to_t"][n["unit"]]),n["unit"]) for n,_ in E.plants(h))
    tight=[ rlabel(h,k) for k,u,c in zip(b["rows"],b["use"],b["caps"]) if u>=c-1e-6]
    au="".join("<tr><td>%s</td><td>%s</td><td>%s</td><td style='text-align:right'>%s</td></tr>"%(ts,us,ac,H.escape(d)[:100]) for ts,us,ac,d in db.execute("select ts,user,action,detail from audit order by id desc limit 8"))
    return '''<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><style>@page{size:A4;margin:14mm}body{font-family:'Noto Kufi Arabic',sans-serif;color:#1d2b36;font-size:11.5px}h1{color:#0b3c5d;font-size:19px;margin:0}h2{color:#0b3c5d;font-size:13.5px;border-bottom:2px solid #1b8a4b;padding-bottom:3px;margin-top:14px}table{width:100%%;border-collapse:collapse}td,th{border:1px solid #ccd5dc;padding:3px 4px;text-align:center}th{background:#eef3f7}.w{background:#fff4d6;border:1px solid #e6c45a;padding:5px 8px;font-size:10.5px;margin:8px 0}</style></head><body>
<h1>التقرير الإداري: قرار الإنتاج على مستوى المجموعة</h1><div>%s | %d مصانع | %d منتجات | بصمة الهرم v%d</div><div class="w">بيانات وهمية. محرك التحقق نسخة وهمية. غير صالح كقرار فعلي.</div>
<h2>الخلاصة</h2><p>خطة الأساس تحقق %s ريال في الشهر على مستوى المجموعة. الموارد المستنفدة في الأساس: %s.</p>
<h2>القطاعات عبر السيناريوهات (ريال/شهر)</h2><table><tr><th>القطاع</th>%s</tr>%s%s%s%s</table>
<h2>المصانع في الأساس (بعملة ووحدة كل مصنع)</h2><table><tr><th>المصنع</th><th>الربح (ريال)</th><th>الربح (محلي)</th><th>الإنتاج (محلي)</th></tr>%s</table>
<h2>آخر الإجراءات في سجل التدقيق (%s)</h2><table><tr><th>الوقت</th><th>المستخدم</th><th>الإجراء</th><th>التفاصيل</th></tr>%s</table>
<h2>حدود التقرير</h2><p>نموذج خطي شهري: لا جدولة زمنية ولا مخزون. التحويل بأسعار صرف ووحدات تجريبية ثابتة. الحل الهرمي يطابق الحل الموحد بفرق %.0e.</p></body></html>'''%(time.strftime("%Y-%m-%d"),len(E.plants(h)),len(h["products"]),hv,f0(b["profit"]),"، ".join(tight) or "لا يوجد",th,rows,tot,dif,st,pl,"السلسلة سليمة" if chain_ok() else "غير سليمة",au,b["gap"])
def report_html():
    r=solve(0)
    if 'plants' not in r: return '<html lang="ar" dir="rtl"><body><h1>التقرير غير متاح</h1><p>%s</p></body></html>'%H.escape(r['status'])
    bi=base_info(0);_c=dq.counts(dq_state()[0])
    roi="<h2>الفرق عن خطوط أساس (قواعد وهمية، مش خطة شركة)</h2><p>الخطة المحسّنة %s ريال/شهر مقابل %s (ملء بالهامش/ساعة) و%s (ملء حسب الكتالوج). الفرق %s و%s ريال/شهر. الفرق السنوي ×12 افتراض مش قياس.</p>"%(f0(r["profit"]),f0(bi["margin"]["profit"]),f0(bi["order"]["profit"]),f0(r["profit"]-bi["margin"]["profit"]),f0(r["profit"]-bi["order"]["profit"]))
    roi+="<h2>جودة البيانات قبل الحل</h2><p>%d حاجب، %d تحذير مفتوح، %d معلومة أو قرار مسجل. التحذيرات المفتوحة تعني إن النموذج استخدم قيمة الهرم رغم تعارض المصادر.</p>"%(_c["block"],_c["warn"],_c["info"])
    return _report_html().replace("<h2>حدود التقرير</h2>",roi+"<h2>حدود التقرير</h2>")
@app.get("/report")
def report():
    u=cur();log(u["u"],u["role"],"عرض التقرير الإداري","")
    return page('<div class="card"><h2>التقرير الإداري</h2><p><a class="btn" href="/report.pdf">تحميل PDF</a></p><iframe srcdoc="%s" style="width:100%%;height:780px;border:1px solid #343a40;border-radius:8px"></iframe></div>'%H.escape(report_html()),"/report")
@app.get("/report.pdf")
def pdf():
    u=cur();d=tempfile.mkdtemp();hp=os.path.join(d,"r.html");p=os.path.join(d,"r.pdf");open(hp,"w").write(report_html())
    for exe in ("google-chrome","chromium","chromium-browser"):
        try:
            subprocess.run([exe,"--headless","--no-sandbox","--disable-gpu","--no-pdf-header-footer","--print-to-pdf="+p,hp],check=True,capture_output=True,timeout=60)
            log(u["u"],u["role"],"تصدير تقرير PDF","");return send_file(p,mimetype="application/pdf",download_name="qarar_report.pdf")
        except Exception: continue
    return report_html()
# ================= v5 additions =================
DEF_W=dict(wp=1,ws=0,we=0)
def model(i,W=None):
    h,_=kv("hier");S,_=kv("scen");W=W or kv("w")[0];h=dq.effective(h,kv("src")[0],kv("dq")[0]);return h,E.build(h,dict(S[i],w=W)),S[i]
def split(m,x):
    out=[];o=0
    for s in m["sites"]: n=len(s["c"]);out.append(np.asarray(x[o:o+n]));o+=n
    return out
def tprofit(m,X): return sum(float(s["ct"]@x) for s,x in zip(m["sites"],X))
def ckey(i): return (kv("hier")[1],kv("scen")[1],kv("w")[1],kv("src")[1],kv("dq")[1],i)
BC={};XC={}
def base_info(i):
    k=ckey(i)
    if k in BC: return BC[k]
    h,m,sc=model(i);out={}
    for mode in ("order","margin"):
        X=E.baseline(m,mode);out[mode]=dict(profit=tprofit(m,X),t=float(sum(x.sum() for x in X)),viol=E.violation(m,X),site={s["id"]:float(s["ct"]@x) for s,x in zip(m["sites"],X)})
    BC[k]=out;return out
def delta_pill(v,unit="%",good=True):
    cls="" if v>=0 else " x";return '<span class="pill%s">%s%+.1f%s</span>'%(cls,"▲ " if v>=0 else "▼ ",v,unit)
def kc(cls,title,val,pill,foot): return '<div class="kc %s"><div class="t"><span>%s</span>%s</div><div class="v">%s</div><div class="f">%s</div></div>'%(cls,title,pill,val,foot)
def kpi_html(i,r):
    tg,_=kv("tgt");bi=base_info(i)["margin"];ap=appr(i,r);dp=(r["profit"]/bi["profit"]-1)*100 if bi["profit"] else 0
    c1=kc("",  "ربح الشهر (ريال)",f0(r["profit"]),delta_pill(dp),"مقابل خط الأساس بالهامش/ساعة: %s"%f0(bi["profit"]))
    c2=kc("" if r["util"]>=tg["util"] else "y","استغلال ساعات الخطوط","%.1f%%"%r["util"],delta_pill(r["util"]-tg["util"]," نقطة"),"الهدف: %d%% (قابل للتعديل في القيود)"%tg["util"])
    c3=kc("" if r["svc"]>=tg["serv"] else "y","تلبية الطلب","%.1f%%"%r["svc"],delta_pill(r["svc"]-tg["serv"]," نقطة"),"الهدف: %d%% | الإنتاج %s طن"%(tg["serv"],f0(r["tonnes"])))
    c4=kc("b" if r["verified"] else "r","التحقق والاعتماد","مؤكد" if r["verified"] else "غير مؤكد",'<span class="pill n">%s</span>'%ap[0],"محرك التحقق: "+H.escape(r.get("vnote") or ""))
    return '<div class="cards">%s%s%s%s</div>'%(c1,c2,c3,c4)
def run_panel(r):
    u=cur();btn='<form method="post" action="/rerun"><button class="btn g">إعادة تشغيل المحرك</button></form>' if u["role"] in ("planner","admin") else ""
    return '<div class="run"><div><h2><span class="dot %s"></span>%s</h2><div style="color:#8e99a3">آخر تشغيل فعلي للحل الهرمي (أرقام مقاسة، مش شريط تقدم تمثيلي)</div></div><div class="m"><div><b>%d</b><span>متغير</span></div><div><b>%d</b><span>جولات تنسيق</span></div><div><b>%.3f ث</b><span>الهرمي</span></div><div><b>%.3f ث</b><span>الموحّد</span></div></div>%s</div>'%("" if r["verified"] else "x","التحسين اكتمل والنتيجة مؤكدة" if r["verified"] else "النتيجة غير مؤكدة",r["nvar"],r["dw_it"],r["dw_t"],r["mono_t"],btn)
@app.post("/rerun")
def rerun():
    u=cur()
    if u["role"] not in ("planner","admin"): return deny("إعادة التشغيل")
    CACHE.clear();BC.clear();XC.clear();r=solve(0);log(u["u"],u["role"],"إعادة تشغيل المحرك","%d جولة، %.3f ث"%(r["dw_it"],r["dw_t"]));return redirect("/")
# ---------- Gantt ----------
PAL=["#2f7fd0","#2aa58a","#d0892f","#a357c9","#c9566a","#6a9a2f","#3aa7c9"]
@app.get("/schedule")
def schedule():
    h,_=kv("hier");S,_=kv("scen");i=int(request.args.get("s",0));r=solve(i)
    sel='<form method="get" class="card" style="display:flex;gap:10px;align-items:center">السيناريو: <select name="s" onchange="this.form.submit()">%s</select><span class="badge %s">%s</span></form>'%("".join('<option value="%d"%s>%s</option>'%(j,"selected" if j==i else "",s["n"]) for j,s in enumerate(S)),"ok" if r.get("verified") else "no","مؤكد" if r.get("verified") else "غير مؤكد")
    if "plants" not in r: return page(sel+"<div class='card'>%s</div>"%r["status"],"/schedule")
    pm={p["name"]:(k,p) for k,p in enumerate(h["products"])};hm=max(max(p["hmax"]) for p in r["plants"].values()) or 1;rows=""
    for n,_ in E.plants(h):
        pl=r["plants"][n["id"]]
        for li in range(2):
            segs="";t=0.0;cap=pl["hmax"][li]
            if cap>0: segs+='<i style="left:0;width:%.2f%%;background:#2f353b;border:0"></i>'%(cap/hm*100)
            for nm,x in sorted(r["gantt"][n["id"]],key=lambda a:pm[a[0].split("|")[2]][0]):
                _,li2,pn=nm.split("|")
                if li2!="خط%d"%(li+1): continue
                k,p=pm[pn];hh=x*p["hrs"];segs+='<i data-h="%.3f" title="%s: %.1f طن، %.1f ساعة" style="left:%.2f%%;width:%.2f%%;background:%s">%s %.0f t</i>'%(hh,pn,x,hh,t/hm*100,hh/hm*100,PAL[k%len(PAL)],pn.split(" ")[0] if hh/hm>.12 else "",x);t+=hh
            lab="%s | خط %d"%(n["name"],li+1);st="متوقف" if cap==0 else "%.0f%% | %.0f/%.0f h"%(100*t/cap,t,cap)
            rows+='<tr><td class="l" style="width:150px">%s</td><td><div class="gt" data-cap="%.1f">%s</div></td><td style="width:150px" class="mono">%s</td></tr>'%(lab,cap,segs,st)
    leg=" ".join('<span class="badge" style="background:%s">%s</span>'%(PAL[k%len(PAL)],p["name"]) for k,p in enumerate(h["products"]))
    ax='<div class="ax"><span>0</span><span>%.0f</span><span>%.0f</span><span>%.0f</span><span>%.0f ساعة</span></div>'%(hm/4,hm/2,hm*.75,hm)
    b=sel+'<div class="card"><h2>جدول الخطوط: ساعات كل منتج على كل خط في الشهر</h2><p>%s</p>%s<table>%s</table><p style="color:#9aa5ae;font-size:12px">حدود الصدق: النموذج شهري. الساعات لكل منتج مأخوذة من حل المحرك (ومؤكدة)، لكن ترتيب الكتل على المحور للعرض فقط حسب ترتيب المنتجات. لا يوجد زمن تغيير بين المنتجات ولا مواعيد تسليم ولا تتابع حقيقي. الخلفية الرمادية = الساعات المتاحة.</p></div>'%(leg,ax,rows)
    return page(b,"/schedule")
# ---------- explain ----------
def explain_data(i):
    k=ckey(i)
    if k in XC: return XC[k]
    h,m,sc=model(i);r=solve(i)
    if "plants" not in r: return None
    d=E.mono_duals(m);nS=d["nS"];yl=d["y"][:2*nS];yc=d["y"][2*nS:];rows=[];lines=[]
    for q,(key,cap,use) in enumerate(zip(m["rows"],m["caps"],r["use"])):
        pr=float(yc[q]);meas=None
        if pr>1e-6:
            dl=max(.01*cap,1e-3);m2=copy.deepcopy(m);m2["caps"][q]+=dl;d2=E.mono_duals(m2);meas=(d2["obj"]-d["obj"])/dl
        rows.append(dict(key=key,cap=float(cap),use=float(use),price=pr,meas=meas))
    for ks,s in enumerate(m["sites"]):
        for li in range(2):
            pr=float(yl[2*ks+li]);meas=None
            if pr>1e-6 and s["b"][li]>0:
                m2=copy.deepcopy(m);dl=.01*s["b"][li];m2["sites"][ks]["b"][li]+=dl;d2=E.mono_duals(m2);meas=(d2["obj"]-d["obj"])/dl
            lines.append(dict(plant=s["name"],li=li,price=pr,meas=meas,used=r["plants"][s["id"]]["hours"][li],cap=float(s["b"][li])))
    why=[]
    for ks,s in enumerate(m["sites"]):
        if r["plants"][s["id"]]["t"]>.05: continue
        adj=[(float(s["c"][j]-s["G"][:,j]@yc-s["A"][:,j]@yl[2*ks:2*ks+2]),s["names"][j],float(s["ub"][j])) for j in range(len(s["c"]))]
        adj=[a for a in adj if a[2]>0];adj.sort(reverse=True);why.append((s["name"],adj[:2],"b" if s["b"].sum()==0 else ""))
    XC[k]=dict(rows=rows,lines=lines,why=why,obj=d["obj"],m=m);return XC[k]
def ar(v,u=""): return "%s%s"%(f0(v),u)
@app.get("/explain")
def explain():
    h,_=kv("hier");S,_=kv("scen");i=int(request.args.get("s",0));r=solve(i);sel='<form method="get" class="card" style="display:flex;gap:10px;align-items:center">السيناريو: <select name="s" onchange="this.form.submit()">%s</select><span class="badge %s">%s</span></form>'%("".join('<option value="%d"%s>%s</option>'%(j,"selected" if j==i else "",s["n"]) for j,s in enumerate(S)),"ok" if r.get("verified") else "no","مؤكد" if r.get("verified") else "غير مؤكد")
    x=explain_data(i)
    if not x: return page(sel+"<div class='card'>%s</div>"%r["status"],"/explain")
    bind=sorted([a for a in x["rows"] if a["price"]>1e-6],key=lambda a:-a["price"]*a["cap"])
    def cmt(a):
        if a["meas"] is None: return "-"
        ok=abs(a["meas"]-a["price"])<=.05*max(1,abs(a["price"]));return '<span class="badge %s">%s</span>'%("ok" if ok else "wait","يطابق" if ok else "يختلف: الحل له أكثر من أساس")
    brow="".join("<tr><td class='l'>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"%(rlabel(h,a["key"]),ar(a["use"]),ar(a["cap"]),ar(a["price"]),ar(a["meas"]) if a["meas"] is not None else "-",cmt(a)) for a in bind)
    lrow="".join("<tr><td class='l'>%s خط %d</td><td>%.0f / %.0f</td><td>%s</td><td>%s</td></tr>"%(l["plant"],l["li"]+1,l["used"],l["cap"],ar(l["price"]),ar(l["meas"]) if l["meas"] is not None else "-") for l in x["lines"] if l["price"]>1e-6)
    pt={p["name"]:0.0 for p in h["products"]}
    for pid,pls in r["gantt"].items():
        for nm,v in pls: pt[nm.split("|")[2]]+=v
    prow=""
    for p in h["products"]:
        dm=p["demand"]*r["sc"]["dm"];pl=pt[p["name"]];full=pl>=dm-1e-3
        prow+="<tr><td class='l'>%s</td><td>%s</td><td>%s</td><td>%.0f%%</td><td>%s</td></tr>"%(p["name"],ar(dm),ar(pl),100*pl/dm,"<span class='badge ok'>الطلب مغطى بالكامل</span>" if full else "<span class='badge wait'>محدود بالموارد أو الساعات</span>")
    wrow="".join("<tr><td class='l'>%s</td><td class='l'>%s</td></tr>"%(nm,"، ".join("%s (%s): هامش بعد خصم تكلفة الموارد %s ريال/طن"%(a[1].split("|")[2],a[1].split("|")[1],f0(a[0])) for a in adj) if not b else "متوقف (سيناريو)") for nm,adj,b in x["why"])
    top=bind[0] if bind else None
    summ="الخطة تحقق %s ريال/شهر. "%f0(r["profit"])+("أغلى قيد على الربح: %s بسعر ظل %s ريال لكل وحدة إضافية."%(rlabel(h,top["key"]),f0(top["price"])) if top else "لا توجد قيود مستنفدة.")
    b=sel+'<div class="card"><h2>ليه هذه الخطة؟</h2><p>%s</p><p style="color:#9aa5ae;font-size:12px">سعر الظل = كم يزيد الربح لو زاد القيد بوحدة، ويطلع من الحل الموحّد (LP). عمود «قياس فعلي» = إعادة حل بعد رفع القيد 1%% وقياس الفرق فعلا. لو الاتنين اتطابقوا، السعر مؤكد بالقياس.</p><table><tr><th class="l">القيد المستنفد</th><th>المستخدم</th><th>السقف</th><th>سعر الظل (ريال/وحدة)</th><th>قياس فعلي</th><th>مقارنة</th></tr>%s</table></div>'%(summ,brow or "<tr><td colspan=6>لا شيء</td></tr>")
    b+='<div class="two"><div class="card"><h2>ساعات الخطوط المستنفدة</h2><table><tr><th class="l">الخط</th><th>ساعات</th><th>سعر الظل (ريال/ساعة)</th><th>قياس فعلي</th></tr>%s</table></div><div class="card"><h2>المنتجات: الطلب مقابل الخطة</h2><table><tr><th class="l">المنتج</th><th>الطلب</th><th>الخطة</th><th>%%</th><th>السبب</th></tr>%s</table></div></div>'%(lrow or "<tr><td colspan=4>لا شيء</td></tr>",prow)
    b+='<div class="card"><h2>مصانع بدون إنتاج، ولماذا</h2><table>%s</table><p style="color:#9aa5ae;font-size:12px">الهامش المعدّل = هامش الطن ناقص (أسعار الظل × استهلاك الموارد المشتركة والساعات). الموجب مع بقاء المصنع بدون إنتاج معناه تعادل. السالب معناه إن تشغيله بيخسر مقارنة بالاستخدام البديل للموارد.</p></div>'%(wrow or "<tr><td>كل المصانع تعمل</td></tr>")
    return page(b,"/explain")
# ---------- ROI ----------
@app.get("/roi")
def roi():
    h,_=kv("hier");S,_=kv("scen");i=int(request.args.get("s",0));r=solve(i);W,_=kv("w")
    sel='<form method="get" class="card" style="display:flex;gap:10px;align-items:center">السيناريو: <select name="s" onchange="this.form.submit()">%s</select></form>'%"".join('<option value="%d"%s>%s</option>'%(j,"selected" if j==i else "",s["n"]) for j,s in enumerate(S))
    if "plants" not in r: return page(sel+"<div class='card'>%s</div>"%r["status"],"/roi")
    bi=base_info(i);info=tree_info(h)
    def row(nm,pf,t,v,fe=""): return "<tr><td class='l'>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"%(nm,f0(pf),f0(t),("%+s (%+.1f%%)"%(f0(r["profit"]-pf),(r["profit"]/pf-1)*100)) if v else "-","مطابقة للقيود" if fe else "مخالفة")
    tb=row("خطة محسّنة (qarar، مؤكدة)",r["profit"],r["tonnes"],False,"x")+row("خط أساس أ: ملء حسب ترتيب الكتالوج",bi["order"]["profit"],bi["order"]["t"],True,"x" if bi["order"]["viol"]<1e-6 else "")+row("خط أساس ب: ملء حسب الهامش/ساعة مصنع بمصنع",bi["margin"]["profit"],bi["margin"]["t"],True,"x" if bi["margin"]["viol"]<1e-6 else "")
    ent="".join("<tr><td class='l'>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"%(n["name"],f0(sum(bi["margin"]["site"][p] for p in info[n["id"]]["plants"])),f0(node_vals(h,r,n["id"],info)["profit"]),f0(node_vals(h,r,n["id"],info)["profit"]-sum(bi["margin"]["site"][p] for p in info[n["id"]]["plants"]))) for n,_ in E.nodes(h) if n["level"] in ("bl","area"))
    pl="".join("<tr><td class='l'>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"%(n["name"],f0(bi["margin"]["site"][n["id"]]),f0(r["plants"][n["id"]]["profit"]),f0(r["plants"][n["id"]]["profit"]-bi["margin"]["site"][n["id"]])) for n,_ in E.plants(h))
    up_o=r["profit"]-bi["order"]["profit"];up_m=r["profit"]-bi["margin"]["profit"]
    wn='<div class="warn">الأوزان الحالية ليست الافتراضية (الربح فقط). الأرقام هنا بالربح الفعلي، فممكن تكون أقل من خط الأساس لأن الخطة بتوازن أهداف تانية.</div>' if W!=DEF_W else ""
    b=sel+wn+'<div class="cards">%s%s%s%s</div>'%(kc("","زيادة شهرية مقابل (ب) الأقوى",f0(up_m),delta_pill(up_m/bi["margin"]["profit"]*100),"ريال/شهر"),kc("b","زيادة سنوية (×12، افتراض ثبات)",f0(up_m*12),'<span class="pill n">افتراض</span>',"مقابل (ب)"),kc("","زيادة شهرية مقابل (أ)",f0(up_o),delta_pill(up_o/bi["order"]["profit"]*100),"ريال/شهر"),kc("y","تكلفة تشغيل النظام","غير مُدخلة",'<span class="pill n">مطلوبة</span>',"بدونها لا يوجد ROI كنسبة"))
    b+='<div class="card"><h2>الخطة المحسّنة مقابل خطوط الأساس</h2><table><tr><th class="l">الخطة</th><th>الربح (ريال/شهر)</th><th>الإنتاج (طن)</th><th>الفرق للمحسّنة</th><th>القيود</th></tr>%s</table></div>'%tb
    b+='<div class="two"><div class="card"><h2>الفرق حسب القطاع والمنطقة (مقابل ب)</h2><table><tr><th class="l">الكيان</th><th>أساس</th><th>محسّن</th><th>الفرق</th></tr>%s</table></div><div class="card"><h2>الفرق حسب المصنع (مقابل ب)</h2><table><tr><th class="l">المصنع</th><th>أساس</th><th>محسّن</th><th>الفرق</th></tr>%s</table></div></div>'%(ent,pl)
    b+='<div class="card" style="color:#9aa5ae;font-size:12px">حدود الصدق: خطوط الأساس قواعد بسيطة عرّفتها أنا للتجربة (مش خطة شركة حقيقية)، وكلها تتحقق من القيود نفسها. الرقم الحقيقي للعائد يحتاج خطة الشركة الفعلية كملف أساس وتكلفة تشغيل النظام. الزيادة السنوية = الشهرية × 12 بافتراض ثبات الظروف، وهو افتراض مش قياس.</div>'
    return page(b,"/roi")
# ---------- constraints ----------
def subtree_ids(h,nid):
    out=set()
    def walk(n,inside):
        inside=inside or n["id"]==nid
        if inside: out.add(n["id"])
        for c in n.get("children",[]): walk(c,inside)
    walk(h["tree"],False);return out
def can_node(u,h,nid): return u["role"]=="admin" or (u["role"]=="planner" and (u["scope"]=="G" or nid in subtree_ids(h,u["scope"])))
@app.get("/constraints")
def constraints():
    u=cur();h,hv=kv("hier");S,_=kv("scen");tg,tv=kv("tgt");i=int(request.args.get("s",0));x=explain_data(i);r=solve(i)
    sel='<form method="get" class="card" style="display:flex;gap:10px;align-items:center">أعمدة الاستخدام وسعر الظل للسيناريو: <select name="s" onchange="this.form.submit()">%s</select></form>'%"".join('<option value="%d"%s>%s</option>'%(j,"selected" if j==i else "",s["n"]) for j,s in enumerate(S))
    if not x: return page(sel+"<div class='card'>%s</div>"%r["status"],"/constraints")
    rows=""
    nodes={n["id"]:n for n,_ in E.nodes(h)}
    for a in x["rows"]:
        k=a["key"];dm=k[0]=="demand"
        if dm: base=[p for p in h["products"] if p["id"]==k[1]][0]["demand"];ed=u["role"] in("planner","admin") and (u["scope"]=="G" or u["role"]=="admin");nm="d|%s"%k[1];sc_=r["sc"]["dm"]
        else: base=nodes[k[0]]["caps"][k[1]];ed=can_node(u,h,k[0]);nm="c|%s|%s"%(k[0],k[1]);sc_=r["sc"]["rm"] if k[1]=="resin" else (r["sc"]["em"] if k[1]=="energy" else 1)
        ut=100*a["use"]/a["cap"] if a["cap"] else 0
        rows+="<tr><td class='l'>%s</td><td>%s</td><td><input name='%s' value='%s' %s></td><td>%s</td><td>%.0f%%</td><td>%s</td></tr>"%(rlabel(h,k),f0(a["use"]),nm,base,"" if ed else "disabled",f0(a["cap"]),ut,"<span class='badge no'>مستنفد، سعر الظل %s</span>"%f0(a["price"]) if a["price"]>1e-6 else "<span class='badge ok'>متاح</span>")
    hr=""
    for n,_ in E.plants(h):
        ed=can_node(u,h,n["id"]);ls=[l for l in x["lines"] if l["plant"]==n["name"]]
        hr+="<tr><td class='l'>%s</td>%s</tr>"%(n["name"],"".join("<td><input name='h|%s|%d' value='%s' %s> <span class='mono'>مستخدم %.0f</span> %s</td>"%(n["id"],li,n["lines"][li],"" if ed else "disabled",ls[li]["used"],"<span class='badge no'>مستنفد</span>" if ls[li]["price"]>1e-6 else "") for li in range(2)))
    gok=u["role"] in("planner","admin") and (u["scope"]=="G" or u["role"]=="admin")
    tgt="<div class='card'><h2>أهداف مؤشرات الأداء (تظهر في بطاقات الرئيسية)</h2>استغلال الخطوط %% <input name='t|util' value='%s' %s> تلبية الطلب %% <input name='t|serv' value='%s' %s></div>"%(tg["util"],"" if gok else "disabled",tg["serv"],"" if gok else "disabled")
    b=sel+'<form method="post" action="/constraints/save"><input type="hidden" name="ver" value="%d"><input type="hidden" name="tver" value="%d"><div class="card"><h2>القيود المشتركة والطلب (السقف الأساسي قبل معاملات السيناريو)</h2><table><tr><th class="l">القيد</th><th>المستخدم</th><th>السقف الأساسي</th><th>السقف الفعلي</th><th>الاستخدام</th><th>الحالة</th></tr>%s</table></div><div class="card"><h2>ساعات الخطوط لكل مصنع</h2><table><tr><th class="l">المصنع</th><th>خط 1</th><th>خط 2</th></tr>%s</table></div>%s<p>نطاقك: <b>%s</b>. الحقول المقفولة خارج صلاحيتك. أي تعديل يخلي الاعتمادات السابقة «قديمة» ويتسجل في سجل التدقيق.</p>%s</form>'%(hv,tv,rows,hr,tgt,u["scope"],"<button class='btn'>احفظ القيود</button>" if u["role"] in("planner","admin") else "")
    return page(b,"/constraints")
@app.post("/constraints/save")
def csave2():
    u=cur()
    if u["role"] not in("planner","admin"): return deny("تعديل القيود")
    h,hv=kv("hier");tg,tv=kv("tgt");f=request.form;ch=[];blocked=[];nodes={n["id"]:n for n,_ in E.nodes(h)};pr={p["id"]:p for p in h["products"]};tn=dict(tg)
    if int(f.get("ver",0))!=hv or int(f.get("tver",0))!=tv: return page("<div class='card'>تعارض نسخ</div>","/constraints","تعارض نسخ: مستخدم آخر عدّل القيود")
    for k,v in f.items():
        p=k.split("|")
        if p[0] not in("c","d","h","t"): continue
        if p[0]=="c":
            n=nodes.get(p[1])
            if not n or p[2] not in n.get("caps",{}): continue
            old=n["caps"][p[2]];new=num(v,old)
            if new<=0 or new==old: continue
            if not can_node(u,h,p[1]): blocked.append(n["name"]);continue
            n["caps"][p[2]]=new;ch.append("%s %s: %s→%s"%(n["name"],p[2],old,new))
        elif p[0]=="d":
            q=pr.get(p[1]);old=q["demand"];new=num(v,old)
            if new<=0 or new==old: continue
            if not(u["role"]=="admin" or u["scope"]=="G"): blocked.append("الطلب");continue
            q["demand"]=new;ch.append("طلب %s: %s→%s"%(q["name"],old,new))
        elif p[0]=="h":
            n=nodes.get(p[1]);li=int(p[2]);old=n["lines"][li];new=num(v,old)
            if new<0 or new==old: continue
            if not can_node(u,h,p[1]): blocked.append(n["name"]);continue
            n["lines"][li]=new;ch.append("%s خط%d: %s→%s"%(n["name"],li+1,old,new))
        else:
            old=tg[p[1]];new=num(v,old)
            if new==old: continue
            if not(u["role"]=="admin" or u["scope"]=="G"): blocked.append("الأهداف");continue
            tn[p[1]]=new;ch.append("هدف %s: %s→%s"%(p[1],old,new))
    if blocked: log(u["u"],u["role"],"رفض صلاحية","تعديل قيود خارج النطاق: "+"، ".join(sorted(set(blocked))))
    if ch:
        hd=any(not c.startswith("هدف") for c in ch)
        if hd and not kvset("hier",h,hv): return page("<div class='card'>تعارض نسخ</div>","/constraints","تعارض نسخ")
        if tn!=tg: kvset("tgt",tn,tv)
        log(u["u"],u["role"],"تعديل قيود","؛ ".join(ch))
    return redirect("/constraints")
# ---------- objective weights / trade-off ----------
def tcalc(i,W):
    h,m,sc=model(i,W);o=E.mono(m)
    if o[0] is None: return None
    X=split(m,o[1]);re=[q for q,k in enumerate(m["rows"]) if k==(h["tree"]["id"],"energy")];hu=sum(float((s["A"]@x).sum()) for s,x in zip(m["sites"],X));hc=sum(float(s["b"].sum()) for s in m["sites"])
    en=sum(float(s["G"][re[0]]@x) for s,x in zip(m["sites"],X)) if re else 0.0;dt=sum(p["demand"] for p in h["products"])*sc["dm"];t=float(sum(x.sum() for x in X))
    return dict(profit=tprofit(m,X),t=t,svc=100*t/dt,en=en,util=100*hu/hc if hc else 0)
def wparse(a,d):
    return dict(wp=min(2,max(0,num(a.get("wp"),d["wp"]))),ws=min(2,max(0,num(a.get("ws"),d["ws"]))),we=min(2,max(0,num(a.get("we"),d["we"]))))
def tfrag(i,W):
    C,_=kv("w");a=tcalc(i,C);b=tcalc(i,W)
    if not a or not b: return "<p>لا حل</p>"
    def ln(nm,k,fmt,better_high=True):
        d=b[k]-a[k];good=(d>=0)==better_high or abs(d)<1e-9;F=lambda v:("{:,.0f}" if fmt=="0" else "{:,.1f}").format(v)
        return "<tr><td class='l'>%s</td><td>%s</td><td><b>%s</b></td><td><span class='pill %s'>%s%s</span></td></tr>"%(nm,F(a[k]),F(b[k]),"" if good else "x","+" if d>=0 else "",F(d))
    t="<table><tr><th class='l'>المؤشر</th><th>المعتمد حاليا</th><th>معاينة الأوزان</th><th>الفرق</th></tr>"+ln("الربح الفعلي (ريال)","profit","0")+ln("الإنتاج (طن)","t","0")+ln("تلبية الطلب %","svc","1")+ln("استهلاك طاقة المجموعة","en","1",False)+ln("استغلال الخطوط %","util","1")+"</table>"
    fr=""
    for ws in (0,.25,.5,1,1.5,2):
        c=tcalc(i,dict(W,ws=ws));fr+="<tr><td>%.2f</td><td>%s</td><td>%s</td><td>%.1f%%</td></tr>"%(ws,f0(c["profit"]),f0(c["t"]),c["svc"])
    fe=""
    for we in (0,.5,1,1.5,2):
        c=tcalc(i,dict(W,we=we));fe+="<tr><td>%.2f</td><td>%s</td><td>%s</td><td>%.1f</td></tr>"%(we,f0(c["profit"]),f0(c["t"]),c["en"])
    return t+"<h2 style='margin-top:14px'>منحنى المفاضلة 1: وزن الخدمة (باقي الأوزان كما في المعاينة)</h2><table><tr><th>وزن الخدمة</th><th>الربح الفعلي</th><th>الإنتاج (طن)</th><th>تلبية الطلب</th></tr>"+fr+"</table><h2 style='margin-top:14px'>منحنى المفاضلة 2: وزن توفير الطاقة</h2><table><tr><th>وزن الطاقة</th><th>الربح الفعلي</th><th>الإنتاج (طن)</th><th>استهلاك الطاقة</th></tr>"+fe+"</table>"
@app.get("/tradeoff/preview")
def tpreview():
    C,_=kv("w");S,_=kv("scen");i=min(int(num(request.args.get("s",0))),len(S)-1);return tfrag(i,wparse(request.args,C))
@app.get("/tradeoff")
def tradeoff():
    u=cur();C,wv=kv("w");S,_=kv("scen");i=min(int(num(request.args.get("s",0))),len(S)-1);W=wparse(request.args,C)
    can=u["role"] in("planner","admin") and (u["scope"]=="G" or u["role"]=="admin")
    sl=lambda k,t,d:'<div class="sl"><label>%s<br><span style="color:#8e99a3;font-size:11px">%s</span></label><input type="range" id="%s" name="%s" min="0" max="2" step="0.05" value="%s" oninput="upd()"><b id="%sv">%s</b></div>'%(t,d,k,k,W[k],k,W[k])
    opts="".join('<option value="%d"%s>%s</option>'%(j,"selected" if j==i else "",s["n"]) for j,s in enumerate(S))
    b='''<div class="two"><form method="post" action="/tradeoff/commit" class="card"><input type="hidden" name="ver" value="%d"><h2>أوزان الأهداف (راجع الأثر قبل الحفظ)</h2>السيناريو للمعاينة: <select id="sel" name="s" onchange="upd()">%s</select>%s%s%s
<p style="font-size:12px;color:#9aa5ae">الهدف = وزن الربح × هامش الطن + وزن الخدمة × %d ريال لكل طن مُسلّم − وزن الطاقة × %d ريال لكل وحدة طاقة (قيم تجريبية). الافتراضي: ربح فقط (1، 0، 0).</p>%s</form>
<div class="card"><h2>المعاينة (بدون تحقق)</h2><div id="pv">%s</div><p style="font-size:12px;color:#9aa5ae">المعاينة حل موحّد سريع للمقارنة فقط. عند الحفظ يشتغل الحل الهرمي ويُتحقق بالمحرك، والاعتمادات السابقة تبقى «قديمة» لحد ما تتجدد.</p></div></div>
<script>function upd(){["wp","ws","we"].forEach(function(k){document.getElementById(k+"v").textContent=document.getElementById(k).value});var p=new URLSearchParams(location.search);["wp","ws","we"].forEach(function(k){p.set(k,document.getElementById(k).value)});p.set("s",document.getElementById("sel").value);fetch("/tradeoff/preview?"+p.toString()).then(function(r){return r.text()}).then(function(t){document.getElementById("pv").innerHTML=t})}</script>'''%(wv,opts,sl("wp","وزن الربح","هامش الطن"),sl("ws","وزن الخدمة","طن مُسلّم"),sl("we","وزن توفير الطاقة","تقليل الاستهلاك"),E.SV,E.EV,"<button class='btn'>احفظ الأوزان وأعد الحل والتحقق</button> <a class='btn g' href='/tradeoff'>إلغاء</a>" if can else "<span class='badge'>للمخطط على مستوى المجموعة فقط</span>",tfrag(i,W))
    return page(b,"/tradeoff")
@app.post("/tradeoff/commit")
def tcommit():
    u=cur()
    if not(u["role"]=="admin" or (u["role"]=="planner" and u["scope"]=="G")): return deny("تعديل أوزان الأهداف")
    C,wv=kv("w");W=wparse(request.form,C)
    if int(request.form.get("ver",0))!=wv: return page("<div class='card'>تعارض نسخ</div>","/tradeoff","تعارض نسخ")
    if W!=C and kvset("w",W,wv): log(u["u"],u["role"],"تعديل أوزان الأهداف","ربح %s، خدمة %s، طاقة %s (كانت %s، %s، %s)"%(W["wp"],W["ws"],W["we"],C["wp"],C["ws"],C["we"]))
    return redirect("/tradeoff")
# ---------- action center ----------
@app.get("/actions")
def actions():
    u=cur();S,_=kv("scen");h,_=kv("hier");todo="";done="";n=0
    can=u["role"] in("approver","admin")
    for i,s in enumerate(S):
        r=solve(i)
        if "plants" not in r: todo+="<tr><td class='l'>%s</td><td><span class='badge no'>لا حل</span></td><td colspan=2>%s</td></tr>"%(s["n"],r["status"]);n+=1;continue
        if not r["verified"]: todo+="<tr><td class='l'>%s</td><td><span class='badge no'>غير مؤكد</span></td><td colspan=2>لا يمكن اعتماد نتيجة لم يؤكدها المحرك</td></tr>"%s["n"];n+=1;continue
        a=appr(i,r)
        form='<form method="post" action="/approve" style="display:flex;gap:6px;justify-content:center"><input type="hidden" name="i" value="%d"><input type="hidden" name="next" value="/actions"><input class="n" name="c" placeholder="ملاحظة" style="width:130px"><button class="btn" name="d" value="ok">اعتماد</button><button class="btn r" name="d" value="no">رفض</button></form>'%i if can else "للمعتمد فقط"
        line="<tr><td class='l'>%s</td><td><span class='badge %s'>%s</span></td><td>%s</td><td>%s</td></tr>"%(s["n"],a[1],a[0],f0(r["profit"]),form if a[1] in("wait","stale") else H.escape(a[2][2]) if a[2] else "")
        if a[1] in("wait","stale"): todo+=line;n+=1
        else: done+=line
    x=explain_data(0);ins=""
    if x:
        bd=sorted([a for a in x["rows"] if a["price"]>1e-6],key=lambda a:-a["price"]*a["cap"])[:3]
        ins="".join("<li>%s: مستنفد، سعر الظل %s ريال/وحدة (<a href='/explain'>التفسير</a>)</li>"%(rlabel(h,a["key"]),f0(a["price"])) for a in bd)
        ins+="".join("<li>مصنع %s بدون إنتاج في الأساس</li>"%w[0] for w in x["why"])
    b='<div class="cards">%s%s%s%s</div>'%(kc("y" if n else "","إجراءات تنتظر","%d"%n,'<span class="pill n">شارة القائمة</span>',"اعتماد، اعتماد قديم، أو نتيجة غير مؤكدة"),kc("","معتمدة/مرفوضة حاليا","%d"%done.count("<tr>"),"","حسب النسخة الحالية للمدخلات"),kc("b","سجل التدقيق","سليم" if chain_ok() else "تم العبث",'<span class="pill n">SHA-256</span>',"كل إجراء مسجل"),kc("","المستخدم",ROLE_AR[u["role"]],"","نطاق: %s"%u["scope"]))
    b+='<div class="card"><h2>بانتظار إجراء</h2><table><tr><th class="l">السيناريو</th><th>الحالة</th><th>الربح</th><th>إجراء</th></tr>%s</table></div>'%(todo or "<tr><td colspan=4>لا يوجد</td></tr>")
    b+='<div class="two"><div class="card"><h2>تمت</h2><table>%s</table></div><div class="card"><h2>ملاحظات من الأساس</h2><ul style="margin:0;padding-inline-start:20px">%s</ul></div></div>'%(done or "<tr><td>لا يوجد</td></tr>",ins or "<li>لا شيء</li>")
    return page(b,"/actions")

# ================= v6: data-quality layer =================
SEV_AR={"block":"حاجب","warn":"تحذير","info":"معلومة"}
def dq_state():
    h,hv=kv("hier");SRC,sv=kv("src");RS,rv=kv("dq");W,_=kv("w");fs=dq.run(h,SRC,W,RS);return fs,dq.counts(fs),dq.layers(fs),rv
def dq_banner():
    fs,C,L,_=dq_state();cls="err" if C["block"] else "warn"
    return '<div class="%s">فحص البيانات قبل الحل: %d حاجب، %d تحذير مفتوح، %d معلومة/قرار. <a href="/findings">افتح النتائج</a></div>'%(cls,C["block"],C["warn"],C["info"]) if (C["block"] or C["warn"]) else ""
LBADGE={"VALID":("ok","سليم VALID"),"WARNING":("wait","تحذير WARNING"),"BLOCK":("no","حاجب BLOCK"),"ASSUMED":("stale","افتراضات")}
@app.get("/findings")
def findings():
    u=cur();h,hv=kv("hier");fs,C,L,rv=dq_state();SRC,_=kv("src")
    def can(f): return u["role"] in("planner","admin") and (u["role"]=="admin" or (can_node(u,h,f["plant"]) if f["plant"] else u["scope"]=="G"))
    top='<div class="card"><h2>نتائج فحص البيانات <span class="pill x">%d تحذير</span> <span class="pill n">%d معلومة</span> %s</h2><div style="color:#9aa5ae">فحوص محسوبة من البيانات (الهرم + ERP + MES + ملف التخطيط) قبل أي حل: تعارض المصادر، المراجع غير المحلولة، قيم غير صالحة، والافتراضات التي اضطر النموذج لها.</div></div>'%(C["warn"],C["info"],'<span class="badge no">%d حاجب: لا حل</span>'%C["block"] if C["block"] else "")
    lt="".join('<tr><td><span class="badge" style="background:#2f7fd0">%s</span></td><td class="l">%s</td><td><span class="badge %s">%s</span></td></tr>'%(k,n,LBADGE[L[k]][0],LBADGE[L[k]][1]) for k,n in dq.LAYERS)
    def card(f):
        sevc={"block":"no","warn":"wait","info":""}[f["sev"]] if f["status"]=="open" else "ok"
        lab=SEV_AR[f["sev"]] if f["status"]=="open" else "محلول"
        form=""
        if f["opts"] and can(f):
            op="".join('<option value="%s"%s>%s</option>'%(v,"selected" if f["choice"]==v else "",t) for v,t in f["opts"])
            form='<form method="post" action="/findings/resolve" style="display:flex;gap:6px;margin-top:6px"><input type="hidden" name="ver" value="%d"><input type="hidden" name="fid" value="%s"><select name="choice">%s</select><button class="btn s">سجّل القرار</button>%s</form>'%(rv,f["id"],op,'<button class="btn g" name="choice" value="">إلغاء القرار</button>' if f["status"]=="resolved" else "")
        elif f["opts"]: form='<div class="mono">القرار لصاحب الصلاحية</div>'
        return '<div style="border-top:1px solid #343a40;padding:8px 0"><span class="badge %s">%s</span> <span class="badge" style="background:#2f7fd0">%s</span> <b>%s</b> <span class="mono">%s</span><div style="margin-top:4px;color:#c4cbd1">%s</div>%s</div>'%(sevc,lab,f["layer"],H.escape(f["title"]),H.escape(f["src"]),H.escape(f["detail"]),form)
    main_=[f for f in fs if f["sev"] in("block","warn")];infos=[f for f in fs if f["sev"]=="info"]
    body='<div class="two" style="grid-template-columns:300px 1fr"><div class="card"><h2>طبقات التحقق</h2><table class="sm">%s</table><p style="font-size:12px;color:#9aa5ae">كل طبقة تُحسب من الفحوص: حاجب يمنع الحل، وتحذير مفتوح يظهر في كل مكان لحد ما يُحسم بقرار مسجل.</p></div><div><div class="card"><h2>تحذيرات وحواجز (%d)</h2>%s</div><div class="card"><h2>الافتراضات والقرارات (%d)</h2>%s</div></div></div>'%(lt,len(main_),"".join(card(f) for f in main_) or "<p>لا يوجد</p>",len(infos),"".join(card(f) for f in infos) or "<p>لا يوجد</p>")
    r=solve(0);eff='<div class="card">تأثير الحالة الحالية على الحل: الأساس %s</div>'%("%s ريال/شهر (%s)"%(f0(r["profit"]),"مؤكد" if r.get("verified") else "غير مؤكد") if "plants" in r else H.escape(r["status"]))
    return page(top+eff+body,"/findings")
@app.post("/findings/resolve")
def fresolve():
    u=cur();h,hv=kv("hier");fs,C,L,rv=dq_state();RS,_=kv("dq");f=request.form;fid=f.get("fid","");ch=f.get("choice","")
    F_=[x for x in fs if x["id"]==fid]
    if not F_ or not F_[0]["opts"]: return page("<div class='card'>نتيجة غير موجودة</div>","/findings","نتيجة غير موجودة")
    x=F_[0]
    if not(u["role"]=="admin" or (u["role"]=="planner" and (can_node(u,h,x["plant"]) if x["plant"] else u["scope"]=="G"))): return deny("حسم نتيجة بيانات")
    if int(f.get("ver",0))!=rv: return page("<div class='card'>تعارض نسخ</div>","/findings","تعارض نسخ: مستخدم آخر حسم نتيجة")
    if ch and ch not in [o[0] for o in x["opts"]]: return redirect("/findings")
    new=dict(RS)
    if ch: new[fid]=ch
    else: new.pop(fid,None)
    if new!=RS and kvset("dq",new,rv): log(u["u"],u["role"],"قرار على نتيجة بيانات" if ch else "إلغاء قرار بيانات","%s | %s | %s"%(fid,x["title"],ch or "-"))
    return redirect("/findings")
def src_check(j):
    assert isinstance(j,dict) and all(k in j for k in("erp","mes","sheet")),"مطلوب erp وmes وsheet"
    for k,v in j["erp"]["lines"].items(): assert len(v)==2 and all(isinstance(x,(int,float)) for x in v),"ساعات ERP غير صالحة "+k
    for k,v in j["mes"]["status"].items(): assert len(v)==2 and all(x in("up","down") for x in v),"حالة MES غير صالحة "+k
    for k,v in j["mes"]["hours"].items(): assert len(v)==2 and all(isinstance(x,(int,float)) for x in v),"ساعات MES غير صالحة "+k
    assert isinstance(j["sheet"]["demand"],dict) and isinstance(j["sheet"]["resin"],dict) and isinstance(j["sheet"].get("rebalance",[]),list),"ملف التخطيط غير صالح"
    for r in j["sheet"].get("rebalance",[]): assert all(k in r for k in("plant","frm","to","product","tonnes")) and r["to"] in(1,2) and r["frm"] in(1,2),"صف إعادة توزيع غير صالح"
@app.get("/sources")
def sources():
    u=cur();SRC,sv=kv("src");adm=u["role"]=="admin"
    cnt="، ".join("%s: %d صف"%(k,sum(len(v) if hasattr(v,"__len__") else 1 for v in SRC[k].values())) for k in("erp","mes","sheet"))
    ed='<form method="post" action="/sources/save"><input type="hidden" name="ver" value="%d"><textarea name="j" style="width:100%%;height:360px;direction:ltr;font-family:monospace;font-size:11px" %s>%s</textarea><br>%s</form>'%(sv,"" if adm else "disabled",H.escape(json.dumps(SRC,ensure_ascii=False,indent=1)),"<button class='btn'>تحقق واحفظ</button>" if adm else "<span class='badge'>التعديل للمدير فقط</span>")
    return page('<div class="card"><h2>مصادر البيانات (ERP / MES / ملف التخطيط)</h2><p>بيانات وهمية مولّدة من الهرم وفيها تعارضات مقصودة لعرض الفحص. في الإنتاج تأتي من موصلات حقيقية (لم تُبنَ هنا). %s</p>%s</div>'%(cnt,ed),"/sources")
@app.post("/sources/save")
def ssave():
    u=cur()
    if u["role"]!="admin": return deny("تعديل المصادر")
    SRC,sv=kv("src")
    try: j=json.loads(request.form["j"]);src_check(j)
    except Exception as e: log(u["u"],u["role"],"ملف مصادر مرفوض",str(e)[:100]);return page("<div class='card'>مرفوض</div>","/sources","الملف مرفوض: "+H.escape(str(e)[:150]))
    if int(request.form.get("ver",0))!=sv or not kvset("src",j,sv): return page("<div class='card'>تعارض نسخ</div>","/sources","تعارض نسخ")
    log(u["u"],u["role"],"تعديل مصادر البيانات","");return redirect("/findings")

if os.environ.get("QARAR_DEMO_QS"):
    @app.get("/_m")
    def _mobile_frame():
        p=request.args.get("p","/");w=int(request.args.get("w",390));hh=int(request.args.get("h",844));sep="&" if "?" in p else "?"
        return '<body style="margin:0;background:#444"><iframe id=f src="%s%sas=%s" style="width:%dpx;height:%dpx;border:0;background:#fff"></iframe><pre id=res style="color:#fff;margin:0"></pre><script>document.getElementById("f").onload=function(){setTimeout(function(){var d=document.getElementById("f").contentDocument.documentElement;document.getElementById("res").textContent="SW="+d.scrollWidth+" CW="+d.clientWidth},300)}</script></body>'%(H.escape(p),sep,request.args.get("as","admin"),w,hh)

if __name__=="__main__":
    threading.Thread(target=lambda:mock.run(port=VER_PORT),daemon=True).start();time.sleep(1);app.run(host="0.0.0.0",port=int(os.environ.get("PORT",8775)),threaded=True)
