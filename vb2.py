"""Bridge: qarar verify hook -> RAKEEZ-feas /p/<id>/verify. Run beside the feasibility app (needs to reach it).
qarar posts {request,candidate,metrics}; candidate keys must be lp, ly, g, buf (loan share, years, grace, opening cash).
Env: FEAS_VERIFY_URL=http://127.0.0.1:<port>/p/<id>/verify   Start: python verify_bridge.py  (port 8766)
Then run qarar with VERIFY_URL=http://127.0.0.1:8766/verify. Result is ok only if compute() says feasible and surrogate agrees."""
import os,json,urllib.request
from flask import Flask,request,jsonify
app=Flask(__name__)
@app.post("/verify")
def verify():
    c=request.get_json().get("candidate") or {}
    try: body={k:float(c[k]) for k in ("lp","ly","g","buf")}
    except Exception as e: return jsonify(ok=False,note=f"candidate missing keys: {e}")
    try:
        r=urllib.request.urlopen(urllib.request.Request(os.environ["FEAS_VERIFY_URL"],json.dumps(body).encode(),{"Content-Type":"application/json","X-Verify-Token":os.environ.get("FEAS_VERIFY_TOKEN","")}),timeout=15)
        j=json.loads(r.read())
    except Exception as e: return jsonify(ok=False,note=f"compute() endpoint failed: {e}")
    return jsonify(ok=bool(j.get("feasible")) and bool(j.get("agree",True)),note=f"compute(): feasible={j.get('feasible')} npv={j.get('npv')} agree={j.get('agree')}")
if __name__=="__main__": app.run(port=8766)
