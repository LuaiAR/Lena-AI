import { useEffect, useRef, useState } from "react";
import { sendBridgeMessage } from "../bridge";
import { useFridayStore } from "../store";
import "./dialogs.css";

export function ApprovalModal() {
  const request = useFridayStore(s => s.approvals[0]);
  const dialog = useRef<HTMLDialogElement>(null);
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    if (!request) return;
    const el = dialog.current!;
    el.showModal();
    el.querySelector("button")?.focus();
    const update = () => {
      tick(Date.now());
      if (Date.now() >= request.expires_at * 1000) useFridayStore.getState().resolve(request.id);
    };
    update();
    const timer = setInterval(update, 250);
    return () => { clearInterval(timer); el.close(); };
  }, [request]);
  if (!request) return null;
  const seconds = Math.max(0, Math.ceil(request.expires_at - now / 1000));
  function answer(decision:string) {
    sendBridgeMessage({type:"approval.response", id:request.id, decision});
  }
  return <dialog ref={dialog} key={request.id} className="lena-dialog approval" aria-modal="true"
    aria-labelledby="action-title" onCancel={e=>{e.preventDefault();answer("deny")}}
    onKeyDown={e=>{
      if(e.key==="Enter" && (e.target as HTMLElement).closest("button")) e.preventDefault();
      if(e.key!=="Tab") return;
      const items=dialog.current!.querySelectorAll<HTMLElement>("button,summary");
      const first=items[0], last=items[items.length-1];
      if(e.shiftKey && document.activeElement===first){e.preventDefault();last.focus()}
      if(!e.shiftKey && document.activeElement===last){e.preventDefault();first.focus()}
    }}>
    <div className="dialog-heading"><code>{request.tool}</code><span>{seconds}s remaining</span></div>
    <h2 id="action-title">{request.summary}</h2>
    <p className="risk">{request.risk_reason || request.reason}</p>
    {request.reason !== request.risk_reason && <p>{request.reason}</p>}
    {Object.entries(request.resolved_paths ?? {}).map(([name,value])=>
      <div key={name}><small>{name}</small><pre>{Array.isArray(value)?value.join("\n"):String(value)}</pre></div>)}
    {request.cwd && <><small>Working directory</small><pre>{request.cwd}</pre></>}
    {request.command && <><small>Command</small><pre>{request.command}</pre></>}
    <details open={request.tool==="create_card"}><summary>{request.tool==="create_card"?"Proposed card":"Arguments"}</summary><pre>{JSON.stringify(request.args,null,2)}</pre></details>
    {request.voice_confirm && <p>You can say 'confirm' or 'cancel'</p>}
    <footer>
      <button onClick={()=>answer("deny")}>Deny</button>
      {request.offer_session_allow && <button onClick={e=>{if(e.detail>0) answer("allow_session")}}>Allow for this session</button>}
      <button className="primary" onClick={e=>{if(e.detail>0) answer("allow_once")}}>Allow once</button>
    </footer>
  </dialog>;
}
