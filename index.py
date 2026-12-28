"""Vercel entry point for CAS. Simulation stays in each browser."""
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from app.assistant import assistant
from app.voice_access import budget

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
WEB = Path(__file__).resolve().parent / "web_dashboard"
COOKIE = "__Host-cassie"
TTL = 12 * 3600
PRIVATE = {"Cache-Control": "private, no-store"}


def origin():
    return os.getenv("CAS_PUBLIC_ORIGIN", "").rstrip("/")


def password():
    return os.getenv("CAS_VOICE_PASSWORD", "").encode()


def configured(conn):
    return bool(origin().startswith("https://") and
                origin() == "https://" + conn.headers.get("host", "") and
                len(password()) >= 16 and os.getenv("GEMINI_API_KEY") and
                os.getenv("GEMINI_API_KEY").encode() != password())


def sign(stamp):
    value = f"cassie-voice|{origin()}|{stamp}".encode()
    return hmac.new(password(), value, hashlib.sha256).hexdigest()


def authorized(conn):
    stamp, _, signature = conn.cookies.get(COOKIE, "").partition(".")
    return (configured(conn) and stamp.isascii() and stamp.isdecimal()
            and len(stamp) <= 12 and 0 <= time.time() - int(stamp) < TTL
            and secrets.compare_digest(signature.encode(), sign(stamp).encode()))


@app.get("/api/assistant")
async def voice_status(request: Request):
    return JSONResponse({"enabled": authorized(request), "configured": configured(request)},
                        headers=PRIVATE)


@app.post("/api/voice-login")
async def login(request: Request):
    if not configured(request) or request.headers.get("origin") != origin():
        return Response(status_code=403, headers=PRIVATE)
    if not budget.permit("owner", "login", 10, 60):
        return Response(status_code=429, headers=PRIVATE)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 512:
            return Response(status_code=413, headers=PRIVATE)
        data.extend(chunk)
    if not secrets.compare_digest(data, password()):
        return Response(status_code=403, headers=PRIVATE)
    stamp = str(int(time.time()))
    response = Response(status_code=204, headers=PRIVATE)
    response.set_cookie(COOKIE, stamp + "." + sign(stamp), max_age=TTL,
                        secure=True, httponly=True, samesite="strict", path="/")
    return response


@app.websocket("/ws/assistant")
async def stream(ws: WebSocket):
    if ws.headers.get("origin") != origin() or not authorized(ws):
        await ws.close(code=1008)
        return
    ws.scope["cas_driver"] = "owner"
    await assistant(ws)


LOGIN = """
<dialog id="voice-login" style="background:#141820;color:#fff;border:0;border-radius:16px;max-width:320px;font:15px system-ui">
  <form style="display:grid;gap:12px">
    <strong>Cassie voice</strong>
    <label>Voice password
      <input type="password" required autocomplete="current-password" style="display:block;width:100%;padding:10px;margin-top:6px">
    </label>
    <small>While enabled, microphone audio goes to Gemini even in a background tab. Usage charges may apply.</small>
    <span role="alert" style="color:#ffa689"></span>
    <div style="display:flex;justify-content:end;gap:12px">
      <button type="button" style="color:#abb4c1;background:none;border:0">Cancel</button>
      <button type="submit" style="background:#97cfff;color:#071224;border:0;border-radius:10px;padding:10px">Enable voice</button>
    </div>
  </form>
</dialog>
<script>
(()=>{
 const dialog=document.getElementById('voice-login'), form=dialog.querySelector('form');
 const field=form.querySelector('input'), error=form.querySelector('[role=alert]');
 const btn=document.getElementById('assistant');
 form.querySelector('[type=button]').onclick=()=>dialog.close();
 dialog.onclose=()=>{form.reset();error.textContent=''};
 form.onsubmit=async e=>{
   e.preventDefault();
   const submit=form.querySelector('[type=submit]');
   submit.disabled=true;
   try{
     const response=await fetch('/api/voice-login',{method:'POST',body:field.value});
     field.value='';
     if(!response.ok){error.textContent=response.status===429?'Try again in one minute.':'Check your voice password.';return}
     dialog.close();
     window.dispatchEvent(new Event('cassie-authorized'));
   }catch{error.textContent='Connection failed.'}
   finally{submit.disabled=false}
 };
 window.addEventListener('cassie-locked',()=>{
   btn.hidden=false;btn.textContent='Unlock voice';
   btn.onclick=()=>{dialog.showModal();field.focus()};
 });
})();
</script>
"""


@app.get("/")
@app.get("/web_dashboard/index.html")
async def home():
    html = (WEB / "index.html").read_text(encoding="utf8")
    html = html.replace('if(location.protocol==="file:")', 'if(location.protocol==="https:"||location.protocol==="file:")')
    html = html.replace('<script src="./assistant.js', LOGIN + '<script src="/assistant.js')
    return HTMLResponse(html, headers={**PRIVATE, "X-Frame-Options": "DENY",
                                       "Permissions-Policy": "microphone=(self)"})


@app.get("/assistant.js")
@app.get("/web_dashboard/assistant.js")
async def voice_js():
    js = (WEB / "assistant.js").read_text(encoding="utf8")
    js = js.replace("control.onclick=()=>{", "const voiceClick=control.onclick=()=>{")
    js = js.replace("if(e.code===1008)", """if(e.code===1006){
          fetch('/api/assistant',{cache:'no-store'}).then(r=>r.json()).then(status=>{
            if(current===a && !status.enabled){
              end(a,'Voice session expired.');
              available=false;
              window.dispatchEvent(new Event('cassie-locked'));
            }
          }).catch(()=>{});
        }
        if(e.code===1008)""")
    js = js.replace("available=!!status?.enabled;", """
      available=!!status?.enabled;
      window.addEventListener('cassie-authorized',()=>{
        available=true;control.onclick=voiceClick;actionMenu.open=false;toggle(true);
      });
      if(!available){
        if(status?.configured)window.dispatchEvent(new Event('cassie-locked'));
        else {control.hidden=false;control.disabled=true;control.textContent='Voice unavailable'}
        return;
      }
    """)
    js = js.replace("end(a,'Voice access denied.');return",
                    "end(a,'Voice access denied.');window.dispatchEvent(new Event('cassie-locked'));return")
    return Response(js, media_type="application/javascript", headers=PRIVATE)


@app.get("/{asset}")
@app.get("/web_dashboard/{asset}")
async def assets(asset: str):
    if asset not in {"manifest.json", "safety.js", "CAS.png"}:
        return Response(status_code=404)
    return FileResponse(WEB / asset)
