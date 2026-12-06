"""Listening page of `editmetry voice manual` (check.html). Plain words for a non-coder: no labels like 'restart-diverged' or
'confidence 77%', no json download as the main action. Opens from disk, no server.

Flow for the owner: 1) listen to the whole cut voice, 2) look only at the removed retakes, tick the wrong ones,
3) the page writes ONE short sentence to paste into the chat ("Voice check: 3, 19 wrong; 86 cut too."),
`editmetry voice apply --sentence "<sentence>"` understands it. The choices.json download stays as a small link.
"""
from __future__ import annotations

import html
import json

TEMPLATE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Voice check</title>
<style>
:root{--bg:#f6f1e7;--card:#fffdf8;--text:#2a2420;--soft:#7a6f64;--line:#e0d6c4;--cut:#b3402a;--keep:#2f7a4d;--accent:#c98a1b}
@media (prefers-color-scheme:dark){:root{--bg:#1d1a17;--card:#292420;--text:#efe7da;--soft:#a39787;--line:#3d352d;--cut:#ef8a74;--keep:#6fcf97;--accent:#e3b04b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:18px/1.55 system-ui,Segoe UI,sans-serif;padding:0 16px 140px}
main{max-width:860px;margin:0 auto}h1{font-size:28px;margin:28px 0 4px}h2{font-size:22px;margin:36px 0 6px}
.note{color:var(--soft);font-size:16px;margin:4px 0 12px}
.box{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px;margin:12px 0}
audio{width:100%;margin-top:6px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin:12px 0}
.card.wrong{border-color:var(--cut);box-shadow:0 0 0 2px var(--cut) inset}
.no{font-weight:700;font-size:15px;color:var(--soft)}
.cut{color:var(--cut);text-decoration:line-through}.keep{color:var(--keep)}
.tag{font-size:15px;color:var(--soft);margin-right:6px}
.warn{margin-top:10px;padding:10px 12px;border-left:4px solid var(--accent);background:var(--bg);border-radius:6px;font-size:16px}
.row{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-top:12px}
button{font:inherit;font-size:17px;border:1px solid var(--line);background:var(--bg);color:var(--text);border-radius:10px;padding:9px 16px;cursor:pointer}
button.main{background:var(--accent);border-color:var(--accent);color:#1d1a17;font-weight:600}
button:focus-visible,input:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
label{display:flex;gap:8px;align-items:center;cursor:pointer;font-weight:600}input[type=checkbox]{width:24px;height:24px}
.bar{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--line);padding:12px 16px}
.bar div{max-width:860px;margin:0 auto;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
#sentence{flex:1;min-width:240px;font-weight:600}
a{color:var(--soft);font-size:14px}
</style></head><body><main>
<h1>Voice check</h1>
<p class="note" id="summary"></p>

<h2>1. Listen to the cut voice from the start</h2>
<div class="box"><p class="note" style="margin:0">Pauses were shortened and repeated takes removed. If you hear a clipped word or a stumble anywhere, write down the minute.</p>
<audio id="main" controls preload="none" src="preview.wav"></audio></div>

<div id="askbox" style="display:none"><h2>Look at these first: they need your decision</h2>
<p class="note">These are not ordinary repeats; each card says what was done and why. If you disagree, tick <b>"This cut is wrong"</b> and it goes back.</p></div>

<h2>2. Removed repeats</h2>
<p class="note">Each card is a place where a sentence was said twice. <b>The first attempt was removed, the last one kept.</b> Press "Listen"; if the cut sounds bad or the removed part is needed, tick <b>"This cut is wrong"</b>.</p>
<div id="retakes"></div>

<h2 id="unsurehead">3. Not sure (these were NOT cut)</h2>
<p class="note" id="unsurenote">These may be repeats too, but the tool was not sure, so it left them. Tick <b>"Cut this too"</b> for any you want removed.</p>
<div id="unsure"></div>

<div id="keptbox" style="display:none"><h2>4. Left on purpose</h2>
<p class="note">Here a word seems to repeat, but on a closer look it is not a retake (the note says why). Listen if you like; if it is wrong, write down the minute.</p></div>
</main>
<div class="bar"><div><span id="sentence"></span><button class="main" id="copy">Copy</button><a href="#" id="download">download as a file</a></div></div>
<script>
const PLAN=__PLAN__;
const mm=t=>Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');
let playing=null;
function play(src){const m=document.getElementById('main');m.pause();if(playing){playing.pause()}playing=new Audio(src);playing.play();}
function ask(k){return !!k.label&&/^ASK:/.test(k.label)}
function card(k,unsure){
  const d=document.createElement('div');d.className='card';d.dataset.id=k.id;d.dataset.unsure=unsure?1:0;
  d.innerHTML='<div class="no">'+(unsure?'Maybe ':'Cut ')+k.id+' · '+mm(k.t0)+'</div>'+
    '<div><span class="tag">Removed:</span><span class="cut">'+(k.removed||'')+'</span></div>'+
    '<div><span class="tag">Kept:</span><span class="keep">'+(k.kept_text||'')+'</span></div>'+
    (ask(k)?'<div class="warn"><b>'+k.label.replace(/^ASK: ?/,'')+'.</b> '+(k.reason||'')+'</div>':'')+
    '<div class="row"><button data-s="'+(unsure?k.before:k.after)+'">▶ Listen'+(unsure?' (as it is now)':' (cut version)')+'</button>'+
    '<button data-s="'+(unsure?k.after:k.before)+'">'+(unsure?'How it would sound cut':'Before the cut')+'</button>'+
    '<label><input type="checkbox"> '+(unsure?'Cut this too':'This cut is wrong')+'</label></div>';
  d.querySelectorAll('button').forEach(b=>b.onclick=()=>play(b.dataset.s));
  d.querySelector('input').onchange=e=>{d.classList.toggle('wrong',e.target.checked&&!unsure);update()};
  return d;
}
const all=PLAN.cuts.filter(k=>k.kind==='retake'&&k.status!=='unsure');
const asks=all.filter(ask);
if(asks.length){const b=document.getElementById('askbox');b.style.display='block';asks.forEach(k=>b.appendChild(card(k,false)));}
all.filter(k=>!ask(k)).forEach(k=>document.getElementById('retakes').appendChild(card(k,false)));
const uns=PLAN.cuts.filter(k=>k.status==='unsure'&&k.kind==='retake');
uns.forEach(k=>document.getElementById('unsure').appendChild(card(k,true)));
if(!uns.length){document.getElementById('unsurehead').remove();document.getElementById('unsurenote').remove();}
const dl=PLAN.deliberate||[];
if(dl.length){const b=document.getElementById('keptbox');b.style.display='block';
  dl.forEach(x=>{const d=document.createElement('div');d.className='card';
    d.innerHTML='<div class="no">around '+mm(x.o)+'</div><div>'+(x.heard||'')+'</div><div class="warn">'+(x.reason||'')+'</div>'+
      '<div class="row"><button>▶ Listen to this spot</button></div>';
    d.querySelector('button').onclick=()=>{if(playing)playing.pause();const m=document.getElementById('main');m.currentTime=Math.max(0,x.o-1.5);m.play()};
    b.appendChild(d)})}
const pauses=PLAN.cuts.filter(k=>k.kind==='pause').length;
const o=PLAN.measured||{};
document.getElementById('summary').textContent='Raw recording '+mm(PLAN.input_s||0)+' → cut '+(o.duration_s?mm(o.duration_s):'?')+'. '+all.length+' repeats removed, '+pauses+' pauses shortened, '+uns.length+' places left because the tool was not sure.';
function chosen(){const w=[],c=[];document.querySelectorAll('.card[data-id]').forEach(d=>{if(!d.querySelector('input').checked)return;(d.dataset.unsure==='1'?c:w).push(+d.dataset.id)});return{w,c}}
function update(){const{w,c}=chosen();let s='Voice check: ';
  if(!w.length&&!c.length)s+='all good.';else{if(w.length)s+=w.join(', ')+' wrong';if(w.length&&c.length)s+='; ';if(c.length)s+=c.join(', ')+' cut too';s+='.'}
  document.getElementById('sentence').textContent=s+'  ← copy this into the chat';document.getElementById('sentence').dataset.s=s;}
document.getElementById('copy').onclick=()=>{navigator.clipboard.writeText(document.getElementById('sentence').dataset.s);document.getElementById('copy').textContent='Copied ✓';setTimeout(()=>document.getElementById('copy').textContent='Copy',1500)};
document.getElementById('download').onclick=e=>{e.preventDefault();const{w,c}=chosen();
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify({undo:w,cut:c},null,1)],{type:'application/json'}));a.download='choices.json';a.click()};
update();
</script></body></html>"""


def esc(s: str | None) -> str:
    return html.escape(s or "")


def write(path, data: dict) -> None:
    s = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(TEMPLATE.replace("__PLAN__", s))


WAIT = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Voice check: not ready</title>
<style>
:root{--bg:#f6f1e7;--card:#fffdf8;--text:#2a2420;--soft:#7a6f64;--line:#e0d6c4;--cut:#b3402a}
@media (prefers-color-scheme:dark){:root{--bg:#1d1a17;--card:#292420;--text:#efe7da;--soft:#a39787;--line:#3d352d;--cut:#ef8a74}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:18px/1.55 system-ui,Segoe UI,sans-serif;padding:0 16px 60px}
main{max-width:860px;margin:0 auto}h1{font-size:28px;margin:28px 0 8px;color:var(--cut)}
.box{background:var(--card);border:1px solid var(--line);border-left:6px solid var(--cut);border-radius:14px;padding:18px;margin:12px 0}
li{margin:8px 0}code{font-size:15px;background:var(--bg);padding:1px 5px;border-radius:5px;word-break:break-all}
</style></head><body><main>
<h1>__TITLE__</h1>
<div class="box"><p><b>This page is not a voice to listen to yet.</b> If you opened it, tell the assistant "the voice is not ready".</p>
<ol>__ITEMS__</ol></div>
</main></body></html>"""


def write_wait(path, title: str, items: list[str]) -> None:
    """'not ready' page written in place of check.html (list not reviewed yet, or the repeat gate failed).
    items are trusted HTML snippets written by the tools themselves."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(WAIT.replace("__TITLE__", esc(title)).replace("__ITEMS__", "".join("<li>%s</li>" % m for m in items)))
