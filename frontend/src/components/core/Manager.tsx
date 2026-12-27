import {useState} from "react";
import type {Payload,Addon} from "../../store";
import {sendBridgeMessage as send} from "../../bridge";
import "./manager.css";

export function Manager({data,online}:{data:Payload;online:boolean}){
  const m=data.manager!;
  const [p,set]=useState(m.preferences),[url,edit]=useState("");
  function act(action:string,r:Addon){send({type:"manage_addon",action,id:r.id,hash:r.hash})}
  return <div className="neuralSettings">
    <h3>Screen understanding</h3>
    <p>{m.vision || "Checking vision…"} · Ask in Talk to inspect your PC screen. Review each capture on the PC.</p>
    <h3>Personality</h3>
    <p>One identity across your phone and PC. These settings change delivery, never permissions.</p>
    <div className="modes">{m.styles.map(style=><button key={style} aria-pressed={style===p.style} onClick={()=>set({...p,style})}>{style}</button>)}</div>
    {p.style==="Custom"&&<textarea aria-label="Custom style" maxLength={280} value={p.custom} placeholder="Describe your preferred tone" onChange={e=>set({...p,custom:e.target.value})}/>}
    <label>Humor <select value={p.humor} onChange={e=>set({...p,humor:Number(e.target.value)})}><option value={0}>Off</option><option value={1}>Occasional</option><option value={2}>Playful</option></select></label>
    <label><input type="checkbox" checked={p.brief} onChange={e=>set({...p,brief:e.target.checked})}/> Brief spoken answers</label>
    <details><summary>Automatic model selection · {Object.keys(p.routes).length} assigned</summary>
      <p>The current model classifies each request. Assigned models load locally and stay active. A change can take a minute.</p>
      {m.routes.map(k=><label key={k}>{k}<select value={p.routes[k]||""} onChange={e=>{
        const routes={...p.routes}; if(e.target.value)routes[k]=e.target.value;else delete routes[k];set({...p,routes});
      }}><option value="">Keep active model</option>{data.models?.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select></label>)}
    </details>
    <button disabled={!online||JSON.stringify(p)===JSON.stringify(m.preferences)} onClick={()=>send({type:"profile_change",...p})}>Save preferences</button>
    <h3>Skill Manager</h3>
    <p>Paste a public GitHub repository with a root SKILL.md, or a direct GitHub file link. References install disabled and supply text only. Apps need a reviewed adapter.</p>
    <input type="url" aria-label="GitHub skill URL" placeholder="https://github.com/owner/repository" maxLength={512} value={url} onChange={e=>edit(e.target.value)}/>
    <button disabled={!online||!url.trim()} onClick={()=>send({type:"manage_addon",action:"install",url:url.trim()})}>Install for review</button>
    {m.addons.map(r=><div className="package" key={r.id}>
      <strong>{r.repo}</strong><small>{r.kind} · {r.rev.slice(0,10)} · {r.running?"Running":r.enabled?"Enabled":"Disabled"}</small>
      {r.kind==="Reference"?<details><summary>{r.path}</summary><pre>{r.preview}</pre></details>:<p>Embedded card · External code runs with your Windows permissions. No keys provided by Lena.</p>}
      {r.recipe&&<details><summary>{r.recipe.title} · {r.enabled?"Available":"Paused"}</summary>
        <ol>{r.recipe.steps.map((step,i)=><li key={i}>{step}</li>)}</ol></details>}
      {r.kind==="Reference"&&r.enabled&&<button disabled={!online} onClick={()=>act("adapt",r)}>{r.recipe?"Rebuild workflow":"Adapt with Lena"}</button>}
      <div className="modes"><button disabled={!online} onClick={()=>act(r.enabled?"disable":"enable",r)}>{r.enabled?"Disable":"Enable"}</button>
      {r.kind==="Reference"?<button disabled={!online} onClick={()=>act("remove",r)}>Remove</button>:<button disabled={!online||!r.enabled} onClick={()=>act(r.running?"stop":"open",r)}>{r.running?"Stop":"Open in Neural Core"}</button>}</div>
    </div>)}
  </div>
}
