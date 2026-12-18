"""Private Amazon Ergo chat: a phone-friendly page on Modal that talks to
Ergo through OpenRouter. No GPU; scales to zero when idle."""
import json
import os

import modal

app = modal.App("ergo-chat")
image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "fastapi==0.115.14", "httpx==0.28.1")
MODEL = "amazon/ergo-1.0"

PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Ergo">
<title>Ergo</title>
<style>
:root{--bg:#f4f5f2;--card:#fff;--fg:#1b1f1a;--mut:#667064;--line:#dfe3dc;--acc:#e08a1e;--me:#1f2a22;--meFg:#f4f5f2;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--bg:#121512;--card:#1b1f1b;--fg:#e9ece6;--mut:#99a396;--line:#2c322c;--acc:#f0a03c;--me:#e9ece6;--meFg:#121512;color-scheme:dark}}
*{box-sizing:border-box}html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--fg);font:16px/1.5 -apple-system,system-ui,sans-serif;display:flex;flex-direction:column;
padding:env(safe-area-inset-top) max(12px,env(safe-area-inset-right)) 0 max(12px,env(safe-area-inset-left))}
header{display:flex;align-items:center;gap:8px;padding:10px 2px}
header b{font-size:18px;flex:1}header b span{color:var(--acc)}
header button{background:none;border:1px solid var(--line);color:var(--fg);border-radius:10px;padding:6px 12px;font:inherit;font-size:14px}
#log{flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:10px;padding:6px 0 12px}
.m{max-width:92%;padding:10px 13px;border-radius:16px;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}
.u{align-self:flex-end;background:var(--me);color:var(--meFg);border-bottom-right-radius:5px}
.a{align-self:flex-start;background:var(--card);border:1px solid var(--line);border-bottom-left-radius:5px}
.a pre{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px;overflow-x:auto;white-space:pre;font-size:13px;margin:6px 0}
.meta{font-size:12px;color:var(--mut);margin-top:4px}
.think{color:var(--mut);font-style:italic}
.err{color:#c0392b}
#empty{margin:auto;text-align:center;color:var(--mut);padding:24px}
form{display:flex;gap:8px;padding:8px 0 calc(10px + env(safe-area-inset-bottom))}
textarea{flex:1;resize:none;font:inherit;padding:10px 12px;border-radius:14px;border:1px solid var(--line);background:var(--card);color:var(--fg);max-height:40vh}
form button{background:var(--acc);color:#1b1206;border:0;border-radius:14px;padding:0 16px;font:600 16px inherit}
form button:disabled{opacity:.5}
</style></head><body>
<header><b>Ergo <span>●</span></b><button id="new" type="button">New chat</button></header>
<div id="log"><div id="empty">Your private Amazon Ergo.<br>Ask it anything.</div></div>
<form id="f"><textarea id="q" rows="1" placeholder="Message Ergo"></textarea><button id="send">Send</button></form>
<script>
const $=id=>document.getElementById(id),log=$('log');
const ls={get(k,d){try{return JSON.parse(localStorage.getItem(k))??d}catch{return d}},set(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch{}}};
let msgs=ls.get('ergo_msgs',[]),busy=false;
function pw(force){let p=ls.get('ergo_pw','');if(!p||force){p=prompt('Chat password')||'';ls.set('ergo_pw',p)}return p}
function esc(s){return s.replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function fmt(s){return esc(s).replace(/```[\w-]*\n?([\s\S]*?)```/g,(_,c)=>'<pre>'+c+'</pre>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/`([^`\n]+)`/g,'<code>$1</code>')}
function bubble(role,html){$('empty')&&$('empty').remove();const d=document.createElement('div');d.className='m '+(role==='user'?'u':'a');d.innerHTML=html;log.appendChild(d);log.scrollTop=log.scrollHeight;return d}
function render(){log.innerHTML='';if(!msgs.length){log.innerHTML='<div id="empty">Your private Amazon Ergo.<br>Ask it anything.</div>';return}for(const m of msgs)bubble(m.role,m.role==='user'?esc(m.content):fmt(m.content)+(m.cost?'<div class="meta">$'+m.cost.toFixed(4)+'</div>':''))}
render();
$('new').onclick=()=>{if(busy)return;msgs=[];ls.set('ergo_msgs',msgs);render()};
const q=$('q');q.addEventListener('input',()=>{q.style.height='auto';q.style.height=q.scrollHeight+'px'});
$('f').onsubmit=async e=>{e.preventDefault();const text=q.value.trim();if(!text||busy)return;
 busy=true;$('send').disabled=true;q.value='';q.style.height='auto';
 msgs.push({role:'user',content:text});ls.set('ergo_msgs',msgs);bubble('user',esc(text));
 const b=bubble('assistant','<span class="think">Thinking…</span>');let out='',cost=0;
 try{const r=await fetch('api/chat',{method:'POST',headers:{'content-type':'application/json',authorization:'Bearer '+pw()},body:JSON.stringify({messages:msgs.map(({role,content})=>({role,content}))})});
  if(r.status===401){pw(true);throw new Error('Wrong password. Tap Send again.')}
  if(!r.ok)throw new Error('Server error '+r.status);
  const rd=r.body.getReader(),dec=new TextDecoder();let buf='';
  for(;;){const {value,done}=await rd.read();if(done)break;buf+=dec.decode(value,{stream:true});
   let i;while((i=buf.indexOf('\n'))>=0){const line=buf.slice(0,i).trim();buf=buf.slice(i+1);
    if(!line.startsWith('data:'))continue;const d=line.slice(5).trim();if(d==='[DONE]')continue;
    let j;try{j=JSON.parse(d)}catch{continue}
    if(j.error)throw new Error(typeof j.error==='string'?j.error:(j.error.message||'Ergo error'));
    const c=j.choices&&j.choices[0]&&j.choices[0].delta;if(c&&c.content){out+=c.content;b.innerHTML=fmt(out);log.scrollTop=log.scrollHeight}
    if(j.usage&&j.usage.cost!=null)cost=j.usage.cost}}
  if(!out)throw new Error('Ergo sent an empty reply. Try again.');
  msgs.push({role:'assistant',content:out,cost});ls.set('ergo_msgs',msgs);
  if(cost)b.innerHTML+='<div class="meta">$'+cost.toFixed(4)+'</div>';
 }catch(x){msgs.pop();ls.set('ergo_msgs',msgs);q.value=text;b.innerHTML='<span class="err">'+esc(x.message)+'</span>'}
 busy=false;$('send').disabled=false};
q.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!/iPhone|iPad|Android/.test(navigator.userAgent)){e.preventDefault();$('f').requestSubmit()}});
</script></body></html>"""


@app.function(image=image, max_containers=1, timeout=900,
              secrets=[modal.Secret.from_local_environ(
                  ["OPENROUTER_API_KEY", "CHAT_PASSWORD"])])
@modal.concurrent(max_inputs=10)
@modal.asgi_app()
def web():
    import hmac

    import httpx
    from fastapi import FastAPI, Request
    from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

    password = os.environ["CHAT_PASSWORD"]
    key = os.environ["OPENROUTER_API_KEY"]
    if len(password) < 8:
        raise RuntimeError("CHAT_PASSWORD must be at least 8 characters")
    api = FastAPI()

    @api.get("/")
    def page():
        return HTMLResponse(PAGE)

    @api.post("/api/chat")
    async def chat(req: Request):
        got = req.headers.get("authorization", "").encode()
        if not hmac.compare_digest(got, f"Bearer {password}".encode()):
            return JSONResponse({"error": "wrong password"}, status_code=401)
        body = await req.json()
        msgs = [{"role": m["role"], "content": str(m["content"])}
                for m in body.get("messages", [])[-60:]
                if m.get("role") in ("user", "assistant")]

        async def stream():
            payload = {"model": MODEL, "messages": msgs, "stream": True,
                       "usage": {"include": True}}
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=20)) as c:
                    async with c.stream(
                            "POST", "https://openrouter.ai/api/v1/chat/completions",
                            headers={"Authorization": f"Bearer {key}",
                                     "X-Title": "Ergo chat"},
                            json=payload) as r:
                        if r.status_code != 200:
                            text = (await r.aread()).decode(errors="replace")[:400]
                            yield "data: " + json.dumps(
                                {"error": f"OpenRouter {r.status_code}: {text}"}) + "\n\n"
                            return
                        async for line in r.aiter_lines():
                            if line.startswith("data:"):
                                yield line + "\n\n"
            except Exception as e:
                yield "data: " + json.dumps({"error": f"{type(e).__name__}: {e}"}) + "\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    return api
