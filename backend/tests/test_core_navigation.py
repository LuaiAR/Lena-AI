"""Optional browser regression. Build frontend/dist before running."""
import os
import shutil
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or (
    Path(os.getenv("ProgramFiles", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe"
)

PROBE = """
<script>
window.WebSocket = class {
  static OPEN=1;
  readyState=1;
  constructor(){setTimeout(()=>this.onopen?.(),20)}
  send(raw){
    const msg=JSON.parse(raw);
    if(!["get_memory","memory_change"].includes(msg.type))return;
    const row={id:"n",title:"Studio",detail:"project",source:"Test",version:"abc",editable:true};
    const payload={rows:[row]};
    if(msg.type==="memory_change"){
      if(msg.action!=="edit"||msg.version!=="abc"||msg.content!=="Studio")return;
      payload.notice="Updated";
      payload.request=msg.request;
    }
    setTimeout(()=>this.onmessage({data:JSON.stringify({type:"memory",payload})}),10);
  }
  close(){}
};
window.addEventListener("load", async () => {
  const wait = () => new Promise(resolve => setTimeout(resolve, 100));
  const q = selector => document.querySelector(selector);
  for (let n=0; n<15 && !q(".coreNav"); n++) await wait();
  if (!q(".nc-bar .coreNav") || q(".rail") || q(".nc-bar").scrollWidth > q(".nc-bar").clientWidth) return;
  const library = q('[aria-controls="nav-Library"]');
  library.click();
  await wait();
  if (q("#nav-Library").hidden) return;
  q('[aria-controls="nav-Manage"]').click();
  await wait();
  if (!q("#nav-Library").hidden || q("#nav-Manage").hidden) return;
  const owners=Array.from(document.querySelectorAll("#nav-Manage button")).slice(-3);
  if (owners.map(b=>b.firstChild.textContent).join("|")!=="Social Assistant|Owner Control|Phone Access Manager")return;
  const calls=[];
  window.__TAURI_INTERNALS__={invoke:async(name,args)=>{
    if(name!=="owner_request")throw new Error("Unexpected native call");
    calls.push(args.page);
    return {platforms:["X"],items:[],goals:[],devices:[{id:"a".repeat(64),scopes:["chat"]}]};
  }};
  for(const button of owners){
    if(q("#nav-Manage").hidden){q('[aria-controls="nav-Manage"]').click();await wait()}
    button.click();await wait();
    if(q(".ow h1")?.textContent!==button.textContent.trim()||q(".hud.workspace"))return;
    if(q(".ow").scrollWidth>q(".ow").clientWidth)return;
    if(button===owners[0]){
      q(".ow .primary").click();await wait();
      if(!q('.ow textarea[name="topic"]'))return;
    }else if(button===owners[1]){
      q(".ow .primary").click();await wait();
      if(!q('.ow textarea[name="goal"]'))return;
    }else{
      if(document.querySelectorAll(".phone-choice input").length!==16||q('.ow input[name="shared_brain"]').checked||!q('.ow input[name="chat"]').checked)return;
      q('.ow input[name="voice"]').click();await wait();
    }
    const form=q(".ow form");
    for(const field of form.querySelectorAll("[required]"))if(!field.value)field.value="test";
    form.requestSubmit();await wait();
    if(!q(".ow-confirm[open]"))return;
    if(button===owners[2]&&!q(".ow-confirm").textContent.includes("Voice"))return;
    q(".ow-confirm button").click();await wait();
  }
  delete window.__TAURI_INTERNALS__;
  if(calls.join(",")!=="assistant,owner,phone")return;
  q(".ow-head button:last-child").click();await wait();
  q('[aria-controls="nav-Manage"]').click();
  await wait();
  q("#nav-Manage button").dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
  await wait();
  if (!q("#nav-Manage").hidden) return;
  library.click();
  await wait();
  q("#nav-Library button").click();
  await wait();
  if (q("dialog[open] #detailTitle")?.textContent !== "Memory" || !q("#nav-Library").hidden) return;
  q(".noteActions button").click();
  await wait();
  if(q(".memoryLibrary textarea")?.value !== "Studio")return;
  q(".memoryLibrary form").requestSubmit();
  await wait();
  if(!q(".memoryLibrary textarea") && q(".memoryLibrary [role=status]").textContent==="Updated")
    document.body.dataset.navigation = "passed";
});
</script>
"""


@pytest.mark.skipif(not Path(CHROME).is_file() or not (DIST / "index.html").exists(),
                    reason="Needs Chrome and a built dashboard")
def test_header_navigation(tmp_path):
    class Dashboard(SimpleHTTPRequestHandler):
        def __init__(self, *args):
            super().__init__(*args, directory=str(DIST))

        def do_GET(self):
            if self.path != "/?view=brain":
                return super().do_GET()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            html = (DIST / "index.html").read_text(encoding="utf-8")
            self.wfile.write(html.replace("<head>", "<head>" + PROBE).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Dashboard) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            page = subprocess.run(
                [str(CHROME), "--headless=new", "--disable-gpu", "--no-first-run",
                 "--disable-background-networking", f"--user-data-dir={tmp_path}",
                 "--window-size=900,560", "--virtual-time-budget=8000", "--dump-dom",
                 f"http://127.0.0.1:{server.server_port}/?view=brain"],
                capture_output=True, check=True, timeout=20, encoding="utf-8",
                errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert 'data-navigation="passed"' in page.stdout
        finally:
            server.shutdown()


@pytest.mark.skipif(not Path(CHROME).is_file() or not (DIST / "index.html").exists(),
                    reason="Needs Chrome and a built dashboard")
def test_dynamic_cards(tmp_path,monkeypatch):
    probe="""
<script>
window.WebSocket=class {
 static OPEN=1;readyState=1;
 constructor(){setTimeout(()=>this.onopen?.(),20)}
 send(raw){
   const msg=JSON.parse(raw);
   if(msg.type==="get_resources"){
     const app={id:"a",repo:"bilawalsidhu/gods-eye-view",kind:"Application",enabled:true,running:true};
     const card={id:"b",title:"Reading",kind:"checklist",items:["Finish chapter"],values:[0],enabled:true,accent:"mint"};
     const payload={manager:{addons:[app]},deck:[card]};
     setTimeout(()=>this.onmessage?.({data:JSON.stringify({type:"resources",payload})}),10)
   }
   if(msg.type==="globe.result"&&msg.id==="proof"&&msg.ok===true)window.verified=true;
   if(msg.type==="card_control"&&msg.action==="check"&&msg.index===0&&window.verified)document.body.dataset.navigation="passed";
 }
 close(){}
};
window.addEventListener("load",async()=>{
 const wait=()=>new Promise(resolve=>setTimeout(resolve,100));
 for(let n=0;n<20&&!document.querySelector(".deckLink");n++)await wait();
 document.querySelector(".deckLink").click();
 for(let n=0;n<20&&!document.querySelector(".deck iframe");n++)await wait();
 const frame=document.querySelector(".deck iframe");
 if(frame.src!=="http://127.0.0.1:4173/?embed=1"||frame.sandbox.contains("allow-top-navigation"))return;
 if(!document.querySelector(".deck").textContent.includes("Finish chapter"))return;
 const reply=data=>window.dispatchEvent(new MessageEvent("message",{origin:"http://127.0.0.1:4173",source:frame.contentWindow,data}));
 reply({type:"gev:ready"});
 await wait();
 window.dispatchEvent(new CustomEvent("lena-view",{detail:{id:"proof",label:"Paris",view:{camera:{lat:48,lon:2,altitude_m:50000},layers:["flights"]}}}));
 await wait();
 if(!document.querySelector(".deck").textContent.includes("Paris"))return;
 reply({type:"gev:view-applied",id:1,ok:true});
 document.querySelector(".deck .readings input").click();
});
</script>"""
    monkeypatch.setitem(globals(),"PROBE",probe)
    test_header_navigation(tmp_path)
