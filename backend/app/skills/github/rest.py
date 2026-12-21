"""Scoped REST helpers and bounded Actions diagnostics."""
from __future__ import annotations

from urllib.parse import quote
from app.github.contracts import API, SHA, SyncError, repo_name, matching

async def api(manager, raw, method, suffix, **kwargs):
    name=repo_name(raw["owner"],raw["repository"])
    return await manager.request(method,API,"/repos/"+name+suffix,auth=True,**kwargs)

async def remote_head(manager, raw, branch, *, missing=False):
    # List matching refs permits distinction between absent branch and API denial.
    result=await api(manager,raw,"GET","/git/matching-refs/heads/"+quote(branch,safe="/"))
    ref=next((r for r in result if r.get("ref")=="refs/heads/"+branch),None)
    if ref is None and missing: return None
    sha=ref.get("object",{}).get("sha") if ref else None
    if not matching(sha,SHA): raise SyncError("Remote branch unavailable.")
    return sha

def compact(items, keys, limit=30):
    return [{k: (str(x[k])[:300] if isinstance(x.get(k),str) else x.get(k)) for k in keys} for x in items[:limit] if isinstance(x,dict)]

async def jobs(manager,raw):
    run=await api(manager,raw,"GET",f"/actions/runs/{raw['run_id']}")
    result=await api(manager,raw,"GET",f"/actions/runs/{raw['run_id']}/jobs",params={"per_page":30})
    rows=[]
    annotations=0
    for j in result.get("jobs",[])[:30]:
        rows.append({**compact([j],["id","name","status","conclusion"])[0],
                     "steps":compact(j.get("steps",[]),["name","number","status","conclusion"],30)})
        prefix=API+"/repos/"+repo_name(raw["owner"],raw["repository"])+"/check-runs/"
        url=j.get("check_run_url","")
        if j.get("conclusion")=="failure" and isinstance(url,str) and url.startswith(prefix) and url[len(prefix):].isdigit() and annotations<5:
            annotations+=1
            try:
                data=await api(manager,raw,"GET","/check-runs/"+url[len(prefix):]+"/annotations",params={"per_page":10})
                rows[-1]["annotations"]=compact(data,["path","start_line","end_line","annotation_level","message"],10)
            except SyncError:
                rows[-1]["annotations"]="Unavailable (check permissions)."
    return {"head":run.get("head_sha"),"branch":run.get("head_branch"),"conclusion":run.get("conclusion"),"jobs":rows}
