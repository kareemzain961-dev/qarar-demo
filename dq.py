"""v6 data-quality layer: checks computed from the data BEFORE solving. Layers: S structure, K references, D values, X cross-source, A assumptions.
Severity: block (no solve), warn (solve allowed, shown), info. Resolutions (user choices) are applied by effective()."""
import copy
LAYERS=[("S","الهيكل"),("K","المراجع"),("D","القيم"),("X","تعارض المصادر"),("A","الافتراضات")]
def _plants(h):
    out=[]
    def w(n):
        if n["level"]=="plant": out.append(n)
        for c in n.get("children",[]): w(c)
    w(h["tree"]);return out
def _nodes(h):
    out=[]
    def w(n):
        out.append(n)
        for c in n.get("children",[]): w(c)
    w(h["tree"]);return out
def F(id,layer,sev,title,detail,src="",opts=None,plant=None): return dict(id=id,layer=layer,sev=sev,title=title,detail=detail,src=src,opts=opts or [],plant=plant,status="open",choice=None)
def pct(a,b): return 100*abs(a-b)/max(abs(a),abs(b),1e-9)
def run(h,S,W,res):
    out=[];PL=_plants(h);pid={n["id"]:n for n in PL};prods={p["id"]:p for p in h["products"]};erp,mes,sh=S["erp"],S["mes"],S["sheet"]
    # ---- S structure
    bls={n["bl"] for n in _nodes(h) if n["level"]=="bl"}
    for p in h["products"]:
        if p["bl"] not in bls: out.append(F("S-prod-"+p["id"],"S","warn","منتج بلا قطاع","المنتج %s يتبع قطاع %s وهو غير موجود في الهرم، فلن يدخل النموذج."%(p["name"],p["bl"]),"hierarchy"))
    for n in PL:
        if sum(n["lines"])<=0: out.append(F("S-cap-"+n["id"],"S","warn","مصنع بلا طاقة","المصنع %s ساعات خطوطه صفر."%n["name"],"hierarchy",plant=n["id"]))
    # ---- K references
    for k in erp["demand"]:
        if k not in prods: out.append(F("K-erpdem-"+k,"K","warn","مرجع غير محلول: منتج","ERP فيه طلب للمنتج %s (%s طن) وهو غير موجود في كتالوج المنتجات. الصف متجاهل."%(k,erp["demand"][k]),"ERP"))
    for k in list(erp["lines"])+list(mes["hours"])+list(mes["status"]):
        if k not in pid and not any(f["id"]=="K-plant-"+k for f in out): out.append(F("K-plant-"+k,"K","warn","مرجع غير محلول: مصنع","المصنع %s موجود في مصدر خارجي وغير موجود في الهرم. الصفوف متجاهلة."%k,"ERP/MES"))
    for n in PL:
        if n["id"] not in erp["lines"]: out.append(F("K-miss-"+n["id"],"K","warn","مصنع بلا بيانات في ERP","المصنع %s (%s) لا يوجد له صف في ERP. لا يمكن مقارنة ساعاته، والنموذج يستخدم قيمة الهرم."%(n["id"],n["name"]),"ERP",plant=n["id"]))
    for i,r in enumerate(sh.get("rebalance",[])):
        if r["plant"] not in pid: out.append(F("K-reb-%d"%i,"K","warn","مرجع غير محلول: إعادة توزيع","صف إعادة التوزيع %d في ملف التخطيط يشير لمصنع غير موجود (%s)."%(i+1,r["plant"]),"Planning sheet"))
        elif r["product"] not in prods: out.append(F("K-reb-%d"%i,"K","warn","مرجع غير محلول: إعادة توزيع","صف إعادة التوزيع %d يشير لمنتج غير موجود (%s)."%(i+1,r["product"]),"Planning sheet"))
    # ---- D values
    for p in h["products"]:
        for f in ("price","cost","demand","hrs"):
            if not p[f]>0: out.append(F("D-%s-%s"%(f,p["id"]),"D","block","قيمة غير صالحة","%s للمنتج %s = %s (لازم يكون أكبر من صفر). لا يمكن الحل."%(f,p["name"],p[f]),"hierarchy"))
        if p["price"]<=p["cost"] and p["price"]>0: out.append(F("D-margin-"+p["id"],"D","warn","هامش سالب","سعر %s (%s) أقل من تكلفته (%s)."%(p["name"],p["price"],p["cost"]),"hierarchy"))
        if p["resin"]>1.0: out.append(F("D-yield-"+p["id"],"D","warn","استهلاك راتنج أكبر من 1 طن/طن","%s: %s"%(p["name"],p["resin"]),"hierarchy"))
    for n in PL:
        for li,hh in enumerate(n["lines"]):
            if hh<0: out.append(F("D-hrs-%s-%d"%(n["id"],li),"D","block","ساعات سالبة","%s خط%d = %s"%(n["name"],li+1,hh),"hierarchy",plant=n["id"]))
            elif hh>720: out.append(F("D-720-%s-%d"%(n["id"],li),"D","warn","ساعات أكبر من ساعات الشهر","%s خط%d = %s ساعة، والشهر 720 ساعة."%(n["name"],li+1,hh),"hierarchy",plant=n["id"]))
        if n["freight"]<0 or n["cost_mult"]<=0: out.append(F("D-pl-"+n["id"],"D","block","قيمة مصنع غير صالحة","%s: شحن %s، معامل تكلفة %s"%(n["name"],n["freight"],n["cost_mult"]),"hierarchy",plant=n["id"]))
    for n in _nodes(h):
        for k,v in n.get("caps",{}).items():
            if not v>0: out.append(F("D-cap-%s-%s"%(n["id"],k),"D","block","سقف غير صالح","سقف %s في %s = %s"%(k,n["name"],v),"hierarchy"))
    # ---- X cross-source
    for n in PL:
        a=erp["lines"].get(n["id"]);m=mes["hours"].get(n["id"]);st=mes["status"].get(n["id"])
        for li in range(2):
            if a and m and pct(a[li],m[li])>5:
                out.append(F("X-hours-%s-%d"%(n["id"],li),"X","warn","ساعات الخط: ERP يخالف MES","%s خط%d: ERP %s ساعة، MES %s ساعة (فرق %.0f%%). النموذج يستخدم قيمة الهرم %s ساعة حتى تختار."%(n["name"],li+1,a[li],m[li],pct(a[li],m[li]),n["lines"][li]),"ERP vs MES",[("erp","اعتمد ERP (%s)"%a[li]),("mes","اعتمد MES (%s)"%m[li])],n["id"]))
            if st and st[li]=="down" and n["lines"][li]>0:
                out.append(F("X-down-%s-%d"%(n["id"],li),"X","warn","خط متوقف في MES لكنه مجدول","%s خط%d حالته «متوقف» في MES، والنموذج يتيح عليه %s ساعة."%(n["name"],li+1,n["lines"][li]),"MES vs Hierarchy",[("down","اعتبر الخط متوقفا (0 ساعة)"),("keep","أؤكد إنه شغال (أبقِ الساعات)")],n["id"]))
    for k,p in prods.items():
        e=erp["demand"].get(k);s=sh["demand"].get(k)
        if e is not None and s is not None and pct(e,s)>5: out.append(F("X-dem-"+k,"X","warn","الطلب: ERP يخالف ملف التخطيط","%s: ERP %s طن، التخطيط %s طن (فرق %.0f%%). النموذج يستخدم %s."%(p["name"],e,s,pct(e,s),p["demand"]),"ERP vs Planning sheet",[("erp","اعتمد ERP (%s)"%e),("sheet","اعتمد التخطيط (%s)"%s)]))
    for n in _nodes(h):
        if n["level"]=="bl" and n["id"] in sh.get("resin",{}) and pct(n["caps"]["resin"],sh["resin"][n["id"]])>2:
            out.append(F("X-resin-"+n["id"],"X","warn","سقف الراتنج: الهرم يخالف ملف التخطيط","%s: الهرم %s، ملف التخطيط %s."%(n["name"],n["caps"]["resin"],sh["resin"][n["id"]]),"Hierarchy vs Planning sheet",[("hier","أبقِ الهرم (%s)"%n["caps"]["resin"]),("sheet","اعتمد التخطيط (%s)"%sh["resin"][n["id"]])]))
    for i,r in enumerate(sh.get("rebalance",[])):
        n=pid.get(r["plant"]);p=prods.get(r["product"])
        if not n or not p: continue
        st=mes["status"].get(r["plant"],["up","up"])[r["to"]-1]
        if st=="down": out.append(F("X-reb-%d"%i,"X","warn","حمل أُعيد توزيعه على خط متوقف","إعادة توزيع: %s خط%d ← خط%d (%s، %s طن)، والخط %d حالته «متوقف» في MES."%(n["name"],r["frm"],r["to"],p["name"],r["tonnes"],r["to"]),"Planning sheet vs MES",[("ack","اطّلعت: هذه الخطة اليدوية غير صالحة ولن تُستخدم")],r["plant"]))
        need=r["tonnes"]*p["hrs"];av=n["lines"][r["to"]-1]
        if need>av: out.append(F("X-rebcap-%d"%i,"X","warn","حمل أكبر من ساعات الخط","إعادة توزيع: %s خط%d يحتاج %.0f ساعة لـ %s طن %s، والمتاح %s ساعة."%(n["name"],r["to"],need,r["tonnes"],p["name"],av),"Planning sheet vs Hierarchy",[("ack","اطّلعت")],r["plant"]))
    # ---- resolution status
    for f in out:
        c=res.get(f["id"])
        if c and (not f["opts"] or c in [o[0] for o in f["opts"]]): f["status"]="resolved";f["choice"]=c
    # ---- A assumptions (computed)
    A=[]
    A.append(F("A-fx","A","info","افتراض: أسعار صرف ثابتة","التحويل بأسعار ثابتة: "+"، ".join("1 %s = %s ريال"%(k,v) for k,v in h["fx_to_SAR"].items() if k!="SAR")+". لا يوجد مصدر أسعار حي.","hierarchy"))
    A.append(F("A-unit","A","info","افتراض: معاملات الوحدات","التحويل للطن: "+"، ".join("1 %s = %s طن"%(k,v) for k,v in h["unit_to_t"].items() if k!="t"),"hierarchy"))
    A.append(F("A-horizon","A","info","افتراض: أفق شهري","النموذج شهري خطي، بدون مخزون ولا تتابع زمني ولا تغيير بين المنتجات.","model"))
    if W!={"wp":1,"ws":0,"we":0}: A.append(F("A-w","A","info","افتراض: أوزان أهداف غير افتراضية","ربح %s، خدمة %s، طاقة %s. النتيجة ليست أقصى ربح."%(W["wp"],W["ws"],W["we"]),"settings"))
    for f in out:
        if f["status"]=="open" and f["sev"]=="warn" and f["layer"] in("X","K") and f["id"].startswith(("X-hours","X-dem","X-resin","X-down","K-miss")):
            A.append(F("A-fb-"+f["id"],"A","info","افتراض مؤقت: قيمة الهرم","%s لم يُحسم، فالنموذج يستخدم قيمة الهرم."%f["title"],"model"))
        if f["status"]=="resolved":
            lab=[o[1] for o in f["opts"] if o[0]==f["choice"]]
            A.append(F("A-res-"+f["id"],"A","info","قرار مسجل","%s: %s"%(f["title"],lab[0] if lab else f["choice"]),"decision"))
    return out+A
def layers(fs):
    r={}
    for k,_ in LAYERS:
        L=[f for f in fs if f["layer"]==k];bl=any(f["sev"]=="block" for f in L);wn=any(f["sev"]=="warn" and f["status"]=="open" for f in L)
        r[k]="BLOCK" if bl else "WARNING" if wn else ("ASSUMED" if k=="A" and L else "VALID")
    return r
def counts(fs):
    return dict(block=sum(1 for f in fs if f["sev"]=="block"),warn=sum(1 for f in fs if f["sev"]=="warn" and f["status"]=="open"),info=sum(1 for f in fs if f["sev"]=="info" or f["status"]=="resolved"))
def effective(h,S,res):
    """apply user resolutions on a copy of the hierarchy; unresolved findings change nothing"""
    h=copy.deepcopy(h);pid={n["id"]:n for n in _plants(h)};nodes={n["id"]:n for n in _nodes(h)};prods={p["id"]:p for p in h["products"]}
    order=sorted(res.items(),key=lambda kv:(0 if kv[0].startswith("X-hours") else 1))
    for fid,c in order:
        p=fid.split("-")
        try:
            if p[1]=="hours":
                n=pid[p[2]];li=int(p[3]);n["lines"][li]=float((S["erp"]["lines"] if c=="erp" else S["mes"]["hours"])[p[2]][li])
            elif p[1]=="down" and c=="down": pid[p[2]]["lines"][int(p[3])]=0.0
            elif p[1]=="dem": prods[p[2]]["demand"]=float((S["erp"]["demand"] if c=="erp" else S["sheet"]["demand"])[p[2]])
            elif p[1]=="resin" and c=="sheet": nodes[p[2]]["caps"]["resin"]=float(S["sheet"]["resin"][p[2]])
        except Exception: pass
    return h
