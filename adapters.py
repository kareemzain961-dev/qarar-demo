"""Adapter pattern: an adapter turns a system's export into the qarar request and back.
Add a system = add one dict of column names (MAPPINGS). No code change in the solver."""
import openpyxl
MAPPINGS={
 "generic": {"sheet":"Products","name":"name","price":"price","cost":"unit_cost","max":"max_demand_t",
             "uses":{"extruder_h":"extruder_h_per_t","resin_t":"resin_t_per_t"},"limits_sheet":"Resources"},
 # Odoo: product.product + mrp.bom + work centers exported to xlsx (field names as in Odoo list view export)
 "odoo":    {"sheet":"Product Variant","name":"Display Name","price":"Sales Price","cost":"Cost","max":"Forecasted Demand",
             "uses":{"extruder_h":"Routing Hours per Ton","resin_t":"BoM Resin per Ton"},"limits_sheet":"Work Center Capacity"},
 # SMACC / RAKEEZ: fill from their export once the real column names are known (placeholder, unverified)
 "rakeez":  {"sheet":"Products","name":"الصنف","price":"سعر البيع","cost":"التكلفة","max":"الطلب الأقصى",
             "uses":{"extruder_h":"ساعات/طن","resin_t":"خامة/طن"},"limits_sheet":"Resources"},
}
def read_xlsx(path,system="generic"):
    m=MAPPINGS[system];wb=openpyxl.load_workbook(path,data_only=True)
    rows=list(wb[m["sheet"]].iter_rows(values_only=True));hd=list(rows[0]);P=[dict(zip(hd,r)) for r in rows[1:] if r[0]]
    lim={r[0]:r[1] for r in list(wb[m["limits_sheet"]].iter_rows(values_only=True))[1:] if r[0]}
    keys=list(m["uses"])
    req={"variables":[{"name":p[m["name"]],"lo":0,"hi":float(p[m["max"]])} for p in P],
         "objective":{"sense":"max","coef":[float(p[m["price"]])-float(p[m["cost"]]) for p in P]},
         "constraints":[{"name":k,"coef":[float(p[m["uses"][k]]) for p in P],"rhs":float(lim[k])} for k in keys],
         "scenarios":{"rhs_mult":[0.9,1.0,1.1]},"time_limit_s":10}
    return req
def write_xlsx(src,out,req,res,verify):
    wb=openpyxl.load_workbook(src);ws=wb.create_sheet("Qarar Result")
    ws.append(["status",res.get("status")]);ws.append(["verified_by_hook",verify.get("ok")]);ws.append(["verify_note",verify.get("note")])
    ws.append([]);ws.append(["product","recommended_t"])
    for k,v in (res.get("candidate") or {}).items(): ws.append([k,v])
    ws.append([]);ws.append(["profit",res.get("metrics",{}).get("objective")])
    for i,c in enumerate(req["constraints"]): ws.append([f"shadow price {c['name']}",(res.get("shadow_prices") or [None]*9)[i]])
    for k,v in res.get("metrics",{}).get("scenario_objectives",{}).items(): ws.append([f"profit if limits x{k}",v])
    wb.save(out)
