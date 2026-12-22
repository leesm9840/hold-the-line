"""Live call board: a page judges (and the demo video) can watch while a call runs.

Events are kept in memory only (last 200), phone numbers are masked, nothing is written to disk.
Access needs ?k=BOARD_TOKEN when that variable is set.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque

EVENTS: deque[dict] = deque(maxlen=200)
_SUBSCRIBERS: set[asyncio.Queue] = set()


def mask(number: str | None) -> str:
    if not number:
        return "unknown"
    return number[:3] + "•" * max(0, len(number) - 5) + number[-2:]


def emit(call: str, kind: str, **data) -> None:
    """kind: call_start | heard | said | engine | phase | mission | end"""
    ev = {"t": round(time.time(), 2), "call": call[-6:] if call else "-", "kind": kind, **data}
    EVENTS.append(ev)
    for q in list(_SUBSCRIBERS):
        try:
            q.put_nowait(ev)
        except asyncio.QueueFull:
            pass


async def stream():
    q: asyncio.Queue = asyncio.Queue(maxsize=500)
    _SUBSCRIBERS.add(q)
    try:
        for ev in list(EVENTS)[-60:]:
            yield f"data: {json.dumps(ev)}\n\n"
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=15)
                yield f"data: {json.dumps(ev)}\n\n"
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
    finally:
        _SUBSCRIBERS.discard(q)


def allowed(k: str | None) -> bool:
    token = os.environ.get("BOARD_TOKEN", "")
    return not token or k == token


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hold the Line · live call board</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--line:#262b36;--text:#eceef2;--muted:#8a93a6;--accent:#ffb020;--ok:#2fbf71;--bad:#ef5350}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 Inter,system-ui,sans-serif}
header{display:flex;align-items:center;justify-content:space-between;padding:18px 28px;border-bottom:1px solid var(--line)}
h1{font-size:18px;margin:0;letter-spacing:-.01em}h1 b{color:var(--accent)}
.live{font-size:12px;color:var(--muted)}.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--bad);margin-right:6px}
.dot.on{background:var(--ok)}
main{display:grid;grid-template-columns:1.4fr 1fr;gap:20px;padding:24px 28px;max-width:1280px;margin:auto}
section{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin:0 0 12px}
#steps{display:flex;gap:8px;margin-bottom:16px}
.step{flex:1;min-width:0;padding:10px;border-radius:10px;background:#11141a;border:1px solid var(--line);color:var(--muted);font-size:13px;text-align:center}
.step.done{color:var(--text);border-color:#3a4150}.step.now{color:#111;background:var(--accent);border-color:var(--accent);font-weight:600}
#log{height:56vh;overflow:auto;display:flex;flex-direction:column;gap:8px}
.msg{max-width:85%;padding:9px 12px;border-radius:12px;background:#11141a;border:1px solid var(--line)}
.msg.agent{align-self:flex-end;background:#1f2633;border-color:#2e3a50}
.msg .who{font-size:11px;color:var(--muted);margin-bottom:2px}
.sys{align-self:center;font-size:12px;color:var(--muted)}
.find{border-left:3px solid var(--ok);padding:10px 12px;margin-bottom:10px;background:#11141a;border-radius:8px}
.find.none{border-left-color:#555}.amt{font-size:28px;font-weight:700;font-variant-numeric:tabular-nums}
.src{font-size:12px;color:var(--muted)}#hold{font-variant-numeric:tabular-nums;font-size:32px;font-weight:700}
.empty{color:var(--muted);font-size:14px}
@media(max-width:860px){main{grid-template-columns:1fr;padding:16px}#log{height:44vh}header{padding:14px 16px}#steps{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:4px}.step{font-size:11px;padding:8px 2px}}
</style></head><body>
<header><h1>Hold the Line <b>·</b> live call board</h1><a href="/call" style="color:var(--accent);font-size:13px">Call from your browser →</a><span class="live"><span class="dot" id="dot"></span><span id="status">connecting…</span></span></header>
<main>
 <section><h2>Call</h2>
  <div id="steps"><div class="step" data-s="intake">1 · Facts</div><div class="step" data-s="menu">2 · Phone menu</div>
  <div class="step" data-s="hold">3 · On hold</div><div class="step" data-s="human">4 · Agent</div><div class="step" data-s="connected">5 · You're connected</div></div>
  <div id="log"><div class="empty">Call the number to start. This page updates live.</div></div></section>
 <section><h2>What the rules say</h2><div id="findings"><div class="empty">No assessment yet.</div></div>
  <h2 style="margin-top:20px">Time on hold (handled by the agent)</h2><div id="hold">0:00</div></section>
</main>
<script>
const order=["intake","menu","hold","human","connected"];let holdStart=null,holdTotal=0;
const log=document.getElementById('log'),fx=document.getElementById('findings');
function step(s){const i=order.indexOf(s);document.querySelectorAll('.step').forEach((e,j)=>{e.className='step'+(j<i?' done':j===i?' now':'')});
 if(s==='hold'&&holdStart===null)holdStart=Date.now();if(s!=='hold'&&holdStart!==null){holdTotal+=Date.now()-holdStart;holdStart=null}}
function add(cls,who,text){const e=log.querySelector('.empty');if(e)e.remove();const d=document.createElement('div');d.className=cls;
 if(who){const w=document.createElement('div');w.className='who';w.textContent=who;d.appendChild(w)}d.appendChild(document.createTextNode(text));
 log.appendChild(d);log.scrollTop=log.scrollHeight}
function findings(list){fx.innerHTML='';if(!list.length){fx.innerHTML='<div class="empty">No rule covers this route.</div>';return}
 for(const f of list){const d=document.createElement('div');d.className='find'+(f.kind==='none'?' none':'');
  const amt=f.kind==='compensation'&&f.amount?`${f.amount} ${f.currency}`:f.kind==='refund'?'Full refund':'Nothing owed';
  d.innerHTML=`<div class="src"></div><div class="amt"></div><div class="src"></div>`;
  d.children[0].textContent=f.regime.replace('_',' ');d.children[1].textContent=amt;d.children[2].textContent=(f.sources||[]).join(' · ');fx.appendChild(d)}}
setInterval(()=>{const ms=holdTotal+(holdStart?Date.now()-holdStart:0),s=Math.floor(ms/1000);document.getElementById('hold').textContent=`${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`},500);
const es=new EventSource('/board/events'+location.search);
es.onopen=()=>{document.getElementById('dot').classList.add('on');document.getElementById('status').textContent='live'};
es.onerror=()=>{document.getElementById('dot').classList.remove('on');document.getElementById('status').textContent='reconnecting…'};
es.onmessage=m=>{const e=JSON.parse(m.data);
 if(e.kind==='call_start'){add('sys','',`Call from ${e.from} (${e.line})`);step('intake')}
 else if(e.kind==='heard')add('msg',e.speaker||'Caller',e.text);
 else if(e.kind==='said')add('msg agent','Hold the Line (AI)',e.text);
 else if(e.kind==='engine')findings(e.findings||[]);
 else if(e.kind==='phase'){step(e.phase);if(e.note)add('sys','',e.note)}
 else if(e.kind==='mission')add('sys','',e.note)
 else if(e.kind==='end')add('sys','','Call ended')};
</script></body></html>"""


CALL_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Call Hold the Line</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--line:#262b36;--text:#eceef2;--muted:#8a93a6;--accent:#ffb020;--bad:#ef5350}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 Inter,system-ui,sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center}
.card{background:var(--panel);border:1px solid var(--line);border-radius:20px;padding:32px;max-width:440px;width:calc(100% - 32px)}
h1{font-size:24px;margin:0 0 6px}p{color:var(--muted);margin:0 0 20px;font-size:14px}
button{width:100%;height:56px;border:0;border-radius:14px;font-size:16px;font-weight:600;cursor:pointer;margin-bottom:10px}
.primary{background:var(--accent);color:#111}.ghost{background:transparent;color:var(--text);border:1px solid var(--line)}
.hang{background:var(--bad);color:#fff;display:none}#status{font-size:13px;color:var(--muted);min-height:20px;margin-top:6px}
.try{font-size:13px;color:var(--muted);border-top:1px solid var(--line);padding-top:14px;margin-top:14px}
a{color:var(--accent)}
</style></head><body><div class="card">
<h1>Call Hold the Line</h1><p>Uses your microphone. The agent is an AI and says so. Calls are not recorded; the live board shows a masked transcript.</p>
<button class="primary" onclick="dial('advocate')">Call the passenger agent</button>
<button class="ghost" onclick="dial('boss')">Play Refund Boss (Margo, Gatebound Airways)</button>
<button class="hang" id="hang" onclick="hang()">Hang up</button>
<div id="status"></div>
<div class="try">Try: "My Gatebound Airways flight from Frankfurt to New York landed five hours late." Then say yes when it offers to call the airline.
Watch it live on the <a href="/board" target="_blank">call board</a>.</div>
</div>
<script src="https://cdn.jsdelivr.net/npm/@twilio/voice-sdk@2/dist/twilio.min.js"></script>
<script>
let device=null, call=null; const st=document.getElementById('status'), hb=document.getElementById('hang');
async function dial(line){
  try{
    st.textContent='Connecting…';
    const r=await fetch('/token'); if(!r.ok){st.textContent=r.status===429?'Too many calls from here. Try again later.':'Could not start a call.';return}
    const {token}=await r.json();
    device=new Twilio.Device(token,{logLevel:1});
    call=await device.connect({params:{line}});
    hb.style.display='block'; st.textContent='Ringing…';
    call.on('accept',()=>st.textContent='Connected. Speak normally.');
    call.on('disconnect',()=>{st.textContent='Call ended.';hb.style.display='none'});
    call.on('error',e=>{st.textContent='Error: '+e.message});
  }catch(e){st.textContent='Error: '+e.message}
}
function hang(){if(call)call.disconnect()}
</script></body></html>"""
