import {useState,useEffect,useRef} from "react";
import {useFridayStore,type Widget,type Addon} from "../../store";
import {sendBridgeMessage as send} from "../../bridge";
import "./deck.css";

function WidgetView({card:c}:{card:Widget}){
  const [remove,confirm]=useState(false);
  function download(){
    const {items,title,accent,kind}=c;
    const blob=new Blob([JSON.stringify({version:1,card:{items,title,accent,kind}},null,2)],{type:"application/json"});
    const a=document.createElement("a");
    a.href=URL.createObjectURL(blob);a.download="lena-card.json";a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),2000);
  }
  const act=(action:string,index?:number)=>send({type:"card_control",action,index,id:c.id});
  return <article className={"plugin "+c.accent+(c.wide?" wide":"")}>
    <small>{c.kind} · {c.enabled?"Active":"Hidden"}</small><h3>{c.title}</h3>
    {c.enabled&&<div className="readings">{c.items.map((label,i)=>{
      const v=c.values[i];
      if(c.kind==="note")return <p key={i}>{label}</p>;
      if(c.kind==="checklist")return <label key={i}><input type="checkbox" checked={!!v} onChange={()=>act("check",i)}/>{label}</label>;
      return <div key={i} className="reading"><span>{label.replace(/_/g," ")}</span>
        {c.kind==="counters"&&<button aria-label={"Decrease "+label} onClick={()=>act("minus",i)}>−</button>}
        <strong>{v}</strong>
        {c.kind==="counters"&&<button aria-label={"Increase "+label} onClick={()=>act("plus",i)}>+</button>}
        {typeof v==="string"&&/^\d+%$/.test(v)&&<meter min="0" max="100" value={parseInt(v)}/>}
      </div>
    })}</div>}
    <div className="actions">{remove?<><button onClick={()=>confirm(false)}>Cancel</button><button onClick={()=>act("remove")}>Delete card and values</button></>:<>
      <button onClick={()=>act("wide")}>{c.wide?"Compact":"Widen"}</button>
      <button onClick={()=>act("enabled")}>{c.enabled?"Disable":"Enable"}</button>
      <button onClick={download}>Export</button><button onClick={()=>confirm(true)}>Remove</button></>}</div>
  </article>
}

const globeOrigin="http://127.0.0.1:4173";
function GlobeFrame(){
  const frame=useRef<HTMLIFrameElement>(null);
  const [ready,setReady]=useState(false),[status,report]=useState("Loading globe…");
  const [lat,y]=useState("24.714"),[lon,x]=useState("46.675"),[alt,z]=useState("800");
  const [layers,layersSet]=useState<string[]>([]);
  const request=useRef(0);
  const [caption,setCaption]=useState("");
  const active=useRef("");
  const last=useRef("");
  useEffect(()=>{
    function apply(event:Event){
      const {id,view,label}=(event as CustomEvent).detail;
      if(!ready||!frame.current?.contentWindow||last.current===id)return;
      last.current=id; active.current=id;
      y(String(view.camera.lat)); x(String(view.camera.lon)); z(String(view.camera.altitude_m/1000));
      layersSet(view.layers); setCaption(label); report("Applying view…");
      frame.current.contentWindow.postMessage({type:"gev:view",id:++request.current,view},globeOrigin);
    }
    window.addEventListener("lena-view",apply);
    return ()=>window.removeEventListener("lena-view",apply);
  },[ready]);
  useEffect(()=>{
    const timer=setTimeout(()=>report("Still loading. Reload if the view stays blank."),45000);
    function receive(e:MessageEvent){
      if(e.origin!==globeOrigin||e.source!==frame.current?.contentWindow)return;
      if(e.data?.type==="gev:ready"){clearTimeout(timer);setReady(true);report("Globe ready")}
      if(e.data?.type==="gev:view-applied"&&e.data.id===request.current){
        report(e.data.ok?"View updated":"Some layers unavailable");
        if(active.current)send({type:"globe.result",id:active.current,ok:e.data.ok===true});
        active.current="";
      }
    }
    window.addEventListener("message",receive);
    return ()=>{clearTimeout(timer);window.removeEventListener("message",receive)};
  },[]);
  return <>
    {caption&&<p role="status">{caption}</p>}
    <form className="camera" onSubmit={e=>{
      e.preventDefault(); if(!ready)return;
      if(active.current)send({type:"globe.result",id:active.current,ok:false});
      active.current="";setCaption("");
      report("Updating…");
      frame.current?.contentWindow?.postMessage({type:"gev:view",id:++request.current,view:{
        camera:{lat:Number(lat),lon:Number(lon),altitude_m:Number(alt)*1000},layers,map:"osm"
      }},globeOrigin);
    }}>
      <label>Lat<input type="number" required step="any" min="-90" max="90" value={lat} onChange={e=>y(e.target.value)}/></label>
      <label>Lon<input type="number" required step="any" min="-180" max="180" value={lon} onChange={e=>x(e.target.value)}/></label>
      <label>km<input type="number" required min="1" max="15000" value={alt} onChange={e=>z(e.target.value)}/></label>
      {["clouds","earthquakes","flights","satellites"].map(layer=><label key={layer}><input type="checkbox" checked={layers.includes(layer)} onChange={e=>layersSet(e.target.checked?[...layers,layer]:layers.filter(k=>k!==layer))}/>{layer}</label>)}
      <button className="primary" disabled={!ready}>Apply view</button><small role="status">{status}</small>
    </form>
    <iframe ref={frame} title="God’s Eye View interactive globe" src={globeOrigin+"/?embed=1"} sandbox="allow-scripts allow-same-origin allow-pointer-lock" referrerPolicy="no-referrer" allow="camera 'none'; microphone 'none'; geolocation 'none'; payment 'none'"/>
  </>
}

function Globe({app,focus,back}:{app:Addon;focus:boolean;back:()=>void}){
  const [full,expand]=useState(false);
  const notice=useFridayStore(s=>s.core.resources?.notice||s.core.resources?.error);
  const [pending,set]=useState("");
  useEffect(()=>{if(notice)set("")},[notice]);
  const [reload,key]=useState(0);
  useEffect(()=>{set("")},[app.enabled,app.running]);
  useEffect(()=>{if(!pending)return;const t=setTimeout(()=>set(""),90000);return ()=>clearTimeout(t)},[pending]);
  const act=(action:string)=>{
    set(action);
    send({type:"manage_addon",action,id:app.id,hash:app.hash});
  };
  return <article className={"plugin globe wide mint"+(full?" expanded":"")}>
    <header><div><small>GEOSPATIAL · {app.running?"Running":app.enabled?"Ready":"Disabled"}</small><h3>God’s Eye View</h3></div>
      <div className="actions">
      {focus&&<button onClick={()=>{expand(false);back()}}>All cards</button>}
      {app.running?<><button onClick={()=>key(reload+1)}>Reload</button><button onClick={()=>expand(!full)}>{full?"Restore":"Expand"}</button><button onClick={()=>act("stop")}>Stop</button></>:
      <button className="primary" disabled={!!pending} onClick={()=>act(app.enabled?"open":"enable")}>{app.enabled?"Open card":"Enable"}</button>}
      {app.enabled&&<button onClick={()=>act("disable")}>Disable</button>}</div>
    </header>
    {pending&&<p role="status">Waiting for approval or service response… <button onClick={()=>set("")}>Dismiss</button></p>}
    {app.running?<GlobeFrame key={reload}/>:
      <div className="orbit"><div/><p>Explore the interactive globe inside Neural Core.<br/>Local application · External data providers · No keys supplied by Lena</p></div>}
  </article>
}

export function Deck({mode,choose}:{mode:"cards"|"globe";choose:(m:"cards"|"globe"|null)=>void}){
  const data=useFridayStore(s=>s.core.resources);
  const online=useFridayStore(s=>s.connected);
  const [brief,edit]=useState(""),[waiting,wait]=useState(false),[notice,tell]=useState("");
  const importer=useRef<HTMLInputElement>(null);
  async function load(file:File){
    try{
      if(file.size>16384)throw Error();
      const manifest=JSON.parse(await file.text());
      if(!manifest?.card||manifest.version!==1)throw Error();
      wait(true);tell("");send({type:"card_import",manifest});
    }catch{tell("Choose a version 1 Lena card JSON file under 16 KB.")}
  }
  const app=data?.manager?.addons.find(a=>a.repo==="bilawalsidhu/gods-eye-view"&&a.kind==="Application");
  const focus=mode==="globe"&&!!app;
  useEffect(()=>{if(online)send({type:"get_resources"});else wait(false)},[online]);
  useEffect(()=>{if(data?.cardNotice!==undefined){wait(false);tell(data.cardNotice);if(data.cardNotice.startsWith("Created"))edit("")}else if(data?.notice||data?.error){tell(data.notice||data.error||"");wait(false)}},[data]);
  useEffect(()=>{if(!waiting)return;const t=setTimeout(()=>{wait(false);tell("Review the pending decision or try again.")},160000);return ()=>clearTimeout(t)},[waiting]);
  return <section className="deck">
    <header><div><small>NEURAL CORE / WORKSPACE</small><h2>Dynamic Card Manager</h2></div><button onClick={()=>choose(null)}>Back to activity</button></header>
    {!online?<p>Reconnect to your local assistant to manage cards.</p>:<>
    {!focus&&<form onSubmit={e=>{e.preventDefault();if(!waiting&&brief.trim()){wait(true);tell("");send({type:"card_design",brief:brief.trim()})}}}>
      <input aria-label="Describe a new card" placeholder="Describe a card, e.g. show CPU load, RAM and open tasks" maxLength={700} value={brief} onChange={e=>edit(e.target.value)}/>
      <button className="primary" disabled={waiting||!brief.trim()}>{waiting?"Designing…":"Design with Lena"}</button>
      <button type="button" disabled={waiting} onClick={()=>importer.current?.click()}>Import JSON</button>
      <input hidden ref={importer} type="file" accept=".json,application/json" onChange={e=>{const file=e.target.files?.[0];if(file)void load(file);e.target.value=""}}/>
    </form>}
    {!focus&&<p>Live PC metrics, task counts, notes, checklists and manual counters. Review each design before saving.</p>}
    {notice&&<p role="status">{notice}</p>}
    <div className="deckGrid">
      {app&&<Globe app={app} focus={focus} back={()=>choose("cards")}/>}
      {!focus&&data?.deck?.map(card=><WidgetView key={card.id} card={card}/>)}
    </div></>}
  </section>
}
