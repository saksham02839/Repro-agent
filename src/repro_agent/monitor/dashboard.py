"""Live monitoring dashboard (B7.10).

A FastAPI app with server-sent events and one static page: phase
timeline, live tool calls, sandbox status, budget gauges, injection
alerts, the approval queue, and the kill button. Clarity over polish.

The dashboard is read-mostly: it reads the audit log, store, budget and
kill switch. The only write actions are the kill trigger (host-controlled
flag file) and approve/deny (via the store). The model cannot reach any
of this — it has no tools that touch the dashboard.
"""

from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse

from ..audit.log import AuditLog
from ..config import Settings
from ..guard.budget import Budget
from ..guard.killswitch import KillSwitch
from ..store import Store


def create_app(settings: Settings) -> FastAPI:
    """Build the FastAPI app bound to the given settings."""
    app = FastAPI(title="Repro Agent Dashboard")
    state_dir = settings.state_dir()
    audit = AuditLog(state_dir / "audit.jsonl")
    store = Store(state_dir / "incidents.db")
    budget = Budget(settings)
    kill = KillSwitch(state_dir, name="dashboard")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return DASHBOARD_HTML

    @app.get("/api/state")
    def get_state() -> dict:
        entries = audit.read_entries()
        incidents = store.list_incidents()
        injection_hits = [
            e for e in entries
            if e.get("event") in ("injection_detected", "policy_denied",
                                  "tool_denied", "comment_failed")
        ]
        approvals = store.list_approvals("pending")
        return {
            "incidents": [
                {
                    "run_id": i.run_id, "repo": i.repo, "sha": i.sha[:12],
                    "status": i.status.value, "state": i.state.value,
                    "root_cause": i.root_cause[:80],
                }
                for i in incidents[-20:]
            ],
            "budget": {
                "steps": budget.steps, "oracle_calls": budget.oracle_calls,
                "llm_calls": budget.llm_calls,
                "tokens": budget.tokens_in + budget.tokens_out,
                "cost_usd": round(budget.cost_usd, 4),
                "killed": kill.is_killed(),
            },
            "injection_hits": len(injection_hits),
            "approvals": [
                {"id": a.id, "tool": a.tool, "status": a.status,
                 "incident_run_id": a.incident_run_id}
                for a in approvals
            ],
            "sandbox": {"backend": settings.sandbox_backend,
                        "network": "none"},
        }

    @app.get("/api/events")
    async def events():
        """Server-sent events: new audit entries stream to the page."""
        async def stream():
            last = len(audit.read_entries())
            while True:
                entries = audit.read_entries()
                if len(entries) > last:
                    for entry in entries[last:]:
                        yield f"data: {json.dumps(entry)}\n\n"
                    last = len(entries)
                # Kill status push.
                yield f"data: {json.dumps({'killed': kill.is_killed()})}\n\n"
                await asyncio.sleep(1.0)
        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.post("/api/kill")
    def trigger_kill(reason: str = "dashboard button") -> dict:
        kill.trigger(reason=reason)
        return {"killed": True, "reason": reason}

    @app.post("/api/approve")
    def approve(approval_id: str, approved: bool = True,
                decided_by: str = "dashboard") -> dict:
        store.decide_approval(approval_id, approved, decided_by,
                              reason="dashboard")
        return {"approval_id": approval_id, "status": "approved" if approved
                else "denied"}

    return app


DASHBOARD_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Repro Agent</title>
<style>
 body{font-family:monospace;background:#111;color:#eee;margin:20px}
 h1{font-size:18px} .card{border:1px solid #333;border-radius:6px;
   padding:12px;margin-bottom:12px;max-width:900px}
 .ok{color:#4f8} .warn{color:#fc6} .bad{color:#f66}
 table{border-collapse:collapse;width:100%} td,th{border:1px solid #333;
   padding:4px 8px;font-size:13px;text-align:left}
 #log{max-height:300px;overflow:auto;font-size:12px}
 button{background:#c33;color:#fff;border:0;padding:8px 16px;
   border-radius:6px;cursor:pointer;font-size:14px}
 .killed{color:#f66;font-weight:bold}
</style></head><body>
<h1>Repro Agent — live monitoring</h1>
<div class="card"><b>Kill switch</b>
 <span id="killed">armed check…</span>
 <button onclick="kill()">KILL</button></div>
<div class="card"><b>Budgets</b> <span id="budget">…</span></div>
<div class="card"><b>Incidents</b> <div id="incidents"></div></div>
<div class="card"><b>Approval queue</b> <div id="approvals"></div></div>
<div class="card"><b>Live audit</b> <div id="log"></div></div>
<script>
const add=(id,html)=>{const el=document.getElementById(id);
  el.innerHTML=html;};
async function refresh(){
  const r=await fetch('/api/state').then(r=>r.json());
  add('incidents', r.incidents.map(i=>
    `<tr><td>${i.run_id}</td><td>${i.state}</td>
     <td class="${i.status.includes('verified')?'ok':
       i.status==='killed'?'bad':'warn'}">${i.status}</td>
     <td>${i.root_cause||''}</td></tr>`).join('')||'<i>none</i>');
  add('budget', `steps ${r.budget.steps} · oracle ${r.budget.oracle_calls}
    · llm ${r.budget.llm_calls} · $${r.budget.cost_usd}
    · injections ${r.injection_hits}`);
  add('approvals', r.approvals.map(a=>
    `<tr><td>${a.id}</td><td>${a.tool}</td>
     <td><button onclick="decide('${a.id}',true)">approve</button>
     <button onclick="decide('${a.id}',false)">deny</button></td></tr>`
    ).join('')||'<i>none</i>');
  document.getElementById('killed').className =
    r.budget.killed?'killed':'ok';
  document.getElementById('killed').textContent =
    r.budget.killed?'KILLED':'running';
}
function kill(){fetch('/api/kill?reason=dashboard').then(refresh);}
function decide(id,ok){
  fetch('/api/approve?approval_id='+id+'&approved='+ok).then(refresh);}
const log=document.getElementById('log');
const es=new EventSource('/api/events');
es.onmessage=e=>{const d=JSON.parse(e.data);
  if(d.killed!==undefined){return;}
  const row=`<div>[${d.ts}] ${d.phase} ${d.event||''}
    ${d.tool?'`+d.tool+'`':''} ${d.decision||''}</div>`;
  log.innerHTML=row+log.innerHTML;};
refresh(); setInterval(refresh, 3000);
</script></body></html>"""


def run_dashboard(settings: Settings, host: str = "0.0.0.0",
                  port: int = 8000) -> None:
    """Run the dashboard with uvicorn (blocking)."""
    import uvicorn

    uvicorn.run(create_app(settings), host=host, port=port)
