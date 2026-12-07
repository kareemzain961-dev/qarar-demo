"""qarar standalone API. Run: python app.py  (Flask, free).
POST /solve            JSON request  -> JSON result (+ verification)
POST /solve/xlsx?system=odoo   multipart file=<xlsx> -> xlsx with 'Qarar Result' sheet
GET  /health
Verification hook (non-RAKEEZ): default = independent re-check (constraints + objective recomputed).
Any host can add its own: set VERIFY_URL env or pass 'verify_url' in request; qarar POSTs {request,candidate,metrics}
and expects {ok:bool,note:str}. RAKEEZ plugs compute() here and only then shows 'best'."""
import os,io,json,tempfile,urllib.request
from flask import Flask,request,jsonify,send_file
import qarar_lib as Q, adapters as A
app=Flask(__name__)
def default_verify(req,res):
    c=res.get("candidate")
    if not c: return {"ok":False,"note":"no candidate"}
    x=list(c.values())
    for v,xi in zip(req["variables"],x):
        if xi<v["lo"]-1e-3 or xi>v["hi"]+1e-3: return {"ok":False,"note":"bound violated"}
    for k in req["constraints"]:
        if sum(a*b for a,b in zip(k["coef"],x))>k["rhs"]+1e-3: return {"ok":False,"note":"constraint violated"}
    obj=sum(a*b for a,b in zip(req["objective"]["coef"],x))
    return {"ok":abs(obj-res["metrics"]["objective"])<=1e-5*max(1,abs(obj)),"note":"independent re-check of constraints and objective"}
def verify(req,res):
    url=req.get("verify_url") or os.environ.get("VERIFY_URL")
    if not url: return default_verify(req,res)
    body=json.dumps({"request":req,"candidate":res.get("candidate"),"metrics":res.get("metrics")}).encode()
    try:
        r=urllib.request.urlopen(urllib.request.Request(url,body,{"Content-Type":"application/json"}),timeout=15)
        return json.loads(r.read())
    except Exception as e: return {"ok":False,"note":f"hook failed: {e}"}
def run(req):
    res=Q.solve(req);v=verify(req,res);res["verification"]=v
    res["checked_by_compute"]=bool(v.get("ok")) if (req.get("verify_url") or os.environ.get("VERIFY_URL")) else False
    if res.get("candidate") and not v.get("ok"):
        res["status"]="unverified, not shown as best"
    return res
@app.get("/health")
def health(): return {"ok":True}
@app.post("/solve")
def solve(): return jsonify(run(request.get_json()))
@app.post("/solve/xlsx")
def solve_xlsx():
    sysname=request.args.get("system","generic");f=request.files["file"]
    d=tempfile.mkdtemp();src=os.path.join(d,"in.xlsx");f.save(src)
    req=A.read_xlsx(src,sysname);res=run(req);out=os.path.join(d,"out.xlsx");A.write_xlsx(src,out,req,res,res["verification"])
    return send_file(out,as_attachment=True,download_name="qarar_result.xlsx")
if __name__=="__main__": app.run(port=8765)
