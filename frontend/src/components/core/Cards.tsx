import {Manager} from "./Manager";
import type {OwnerPage} from "./OwnerWorkspace";
import {MemoryLibrary} from "./MemoryLibrary";
import {useEffect,useRef,useState} from "react";
import {sendBridgeMessage as send} from "../../bridge";
import {useFridayStore,type CoreRow} from "../../store";
import {safe} from "./safe";

function Signal(){
  return <svg className="signal" viewBox="0 0 260 58" preserveAspectRatio="none" aria-hidden="true">
    <defs><linearGradient id="flow"><stop stopColor="#973cff"/><stop offset=".42" stopColor="#c879ff"/><stop offset="1" stopColor="#36eaff"/></linearGradient></defs>
    {Array.from({length:14},(_,j)=><path key={j} stroke="url(#flow)" fill="none" opacity={j===0?1:.18}
      d={Array.from({length:131},(_,i)=>[i?"L":"M",2*i,29+Math.sin(i*.115+j*.07-2)*(12+Math.cos(i*.095)*8+j*.3)+j*.55].join(" ")).join(" ")}/>)}
  </svg>
}
function DegreePlot(){
  const graph=useFridayStore(s=>s.core.graph);
  const counts=new Map((graph?.node_pages?.flat()??[]).slice(0,400).map(n=>[n.id,0]));
  for(const edge of (graph?.edge_pages?.flat()??[]).slice(0,1200)){
    for(const id of [edge.source,edge.target])if(counts.has(id))counts.set(id,counts.get(id)!+1);
  }
  const values=[...counts.values()].slice(0,50);
  const max=Math.max(1,...values);
  return <svg className="plot" viewBox="0 0 120 52" role="img" aria-label="Links per node, first 50 nodes">
    <polyline fill="none" stroke="#c38bff" strokeWidth="1.5" points={values.map((v,i)=>[i*118/Math.max(1,values.length-1),48-v*43/max].join(",")).join(" ")}/>
  </svg>
}
const labels={insights:"Insights",tasks:"Tasks",rules:"Rules",knowledge:"Knowledge",resources:"Resources",overview:"Needs you",evidence:"Evidence"};
type Key=keyof typeof labels;
type View=Key|"memory";
const rows=(list?:CoreRow[])=>list?.slice(0,50)??[];
function folder(id?:string){send({type:id?"remove_watched_folder":"add_watched_folder",id})}
function decide(kind:string,id:string,choice:string){
  send({type:"review_decision",kind,id,choice});
}
function Decision({row}:{row:CoreRow}){
  const connected=useFridayStore(s=>s.connected);
  const choices=row.kind==="knowledge"?[["keep","Keep"],["discard","Discard"]]:
    [["approve",row.kind==="rule"?"Activate rule":row.kind==="skill"?"Learn workflow":"Save lesson"],["reject","Reject"]];
  return <div className="decision">
    <p>{safe(row.advice)}</p>
    {choices.map(([choice,label])=><button key={choice} disabled={!connected}
      onClick={()=>decide(row.kind,row.id,choice)}>{label}</button>)}
  </div>
}
function Sources(){
  const {connected,core}=useFridayStore();
  const data=core.knowledge;
  if(!data)return null;
  const all=data.rows??[];
  const pending=all.filter(r=>!r.decision&&r.status==="assumed");
  function group(title:string,list:CoreRow[],bulk=false){
    if(!list.length)return null;
    return <details className="sourceGroup">
      <summary>{title} <span className="chip">{list.length}</span></summary>
      {bulk&&data?.assumedId&&<div className="decision">
        <button disabled={!connected} onClick={()=>decide("knowledge",data.assumedId!,"keep")}>Keep all {list.length}</button>
        <button disabled={!connected} onClick={()=>decide("knowledge",data.assumedId!,"discard")}>Discard all {list.length}</button>
      </div>}
      {list.map(r=><article key={r.id}>
        <div><strong>{safe(r.title)}</strong><small>{safe(r.folder)} · {safe(r.status)} · {safe(r.detail)}</small></div>
        <div className="decision">
          {r.decision!=="keep"&&<button disabled={!connected} onClick={()=>decide("knowledge",r.id,"keep")}>Keep</button>}
          {r.decision!=="discard"&&<button disabled={!connected} onClick={()=>decide("knowledge",r.id,"discard")}>Discard</button>}
          {!!r.decision&&!data?.auto&&<button disabled={!connected} onClick={()=>decide("knowledge",r.id,"restore")}>Reset</button>}
        </div>
      </article>)}
    </details>
  }
  return <section><h3>Source folders</h3>
    <p>Discard excludes indexed material from answers. Original files stay intact. Keeping a source does not verify its claims.</p>
    <button disabled={!connected} aria-pressed={!!data.auto} onClick={()=>decide("knowledge","sorting",data.auto?"manual":"auto")}>
      {data.auto?"Turn off automatic sorting":"Let Lena sort automatically"}</button>
    <p>Automatic sorting keeps ordinary references and excludes flagged or outdated sources. Your manual choices take priority.</p>
    {group("Assumed",pending,true)}
    {group("Other sources",all.filter(r=>!r.decision&&r.status!=="assumed"))}
    {group("Kept",all.filter(r=>r.decision==="keep"))}
    {group("Discarded",all.filter(r=>r.decision==="discard"))}
    {!all.length&&<small>No indexed sources yet</small>}
  </section>
}
function InsightActions({row}:{row:CoreRow}){
  const connected=useFridayStore(s=>s.connected);
  const decide=(action:string)=>send({type:"insight_decision",id:row.id,action});
  return <div className="insightActions" role="group" aria-label={safe(row.title)}>
    {row.status==="New"&&<button disabled={!connected} title="Save for review while relevant" onClick={()=>decide("approve")}>Approve</button>}
    {row.status!=="Task created"&&<button disabled={!connected} onClick={()=>decide("task")}>Create task</button>}
    <button disabled={!connected} onClick={()=>decide("dismiss")}>Dismiss</button>
  </div>
}
function Gauge({title,value,total}:{title:string;value?:string;total?:number}){
  const [available,max]=value?.replace(/,/g,"").match(/\d+/g)?.map(Number)??[];
  const capacity=total??max;
  return <div className="gauge"><div>{title} <small>{safe(value)||"Unavailable"}</small></div>
    {capacity>0&&available!=null&&<meter aria-label={title+" available"} min={0} max={capacity} value={available}/>}</div>
}
function Card({name,open}:{name:Key;open:(key:View,id?:string)=>void}){
  const {core,connected,evidence,evidenceRows}=useFridayStore();
  const data=name==="evidence"?undefined:core[name];
  const list=rows(data?.rows);
  const jobs=list[2];
  const discoveries=core.folders?.ideas?.length ?? 0;
  const folders=core.folders?.rows??core.knowledge?.folders;
  const body=()=>{
    switch(name){
      case "tasks":return <>
        {list.slice(0,3).map(r=><div className="clip" key={r.id} title={safe(r.status)}><i className={r.status}/>{safe(r.title)}</div>)}
        {!list.length&&"No tasks"}<div className="clip accent" title={safe(data?.next_title)}>Next: {safe(data?.next_title)||"None ready"}</div></>;
      case "rules":return <><div className="stats"><div className="ring" style={{background:"conic-gradient(#b15bff, #4e9aff "+(100*(data?.active??0)/Math.max(1,(data?.active??0)+(data?.pending??0)))+"%,#30284d 0)"}}><strong>{(data?.active??0)+(data?.pending??0)}</strong></div><span><b>{data?.active??"-"}</b> Active</span><span><b>{data?.pending??"-"}</b> Pending</span></div>{!!data?.suggestions?.length&&<div className="accent">{data.suggestions.length} suggested</div>}</>;
      case "knowledge":return <><DegreePlot/><div className="metric"><strong>{data?.counts?.sources??0}</strong> sources</div><div>{folders?.length??0} watched folders {discoveries>0 && <strong className="accent"> / {discoveries} {discoveries===1?"idea":"ideas"}</strong>}</div>
        <button disabled={!connected} onClick={()=>folder()}>+ Add folder</button></>;
      case "resources":return <>
        <Gauge title="RAM free" value={list[0]?.detail} total={data?.ram_total}/>
        <Gauge title="VRAM free" value={list[1]?.detail}/>
        <div title={safe(jobs?.detail)}>Background {jobs?.status==="ready"?"running":"paused"} &middot; {safe(jobs?.detail)}</div></>;
      case "insights":return <>
        {data?.notice&&<small role="status">{safe(data.notice)}</small>}
        {list.length?<div className="insightPreview">
          <strong className="clip" title={safe(list[0].title)}>{safe(list[0].title)}</strong>
          <div className="why" title={safe(list[0].detail)}>{safe(list[0].detail)}</div>
          <InsightActions row={list[0]}/>
        </div>:data?.saved?.length?"View reviewed insights":"No new patterns yet"}
      </>;
      case "overview":return list.length?list.map(r=><div key={r.id} className="review"><span className="clip" title={safe(r.title)}>{safe(r.title)}</span><button disabled={!connected} onClick={()=>open("overview",r.id)}>Review</button></div>):"Nothing pending";
      case "evidence":return <><Signal/><div className="receiptSummary" data-state={evidenceRows[evidenceRows.length-1]?.status}>{safe(evidence)||"No notes or tools used"}</div></>;
    }
  };
  return <section className={"card glass "+name} onClick={e=>{
    if(!(e.target as Element).closest("button"))open(name);
  }}>
    <button className="heading" aria-haspopup="dialog" onClick={()=>open(name)}>{labels[name]}{(name==="overview"||name==="insights")&&<b>{list.length}</b>}<span aria-hidden="true">&#8599;</span></button>
    <div className="summary">{safe(data?.error)||(!data&&name!=="evidence"?(connected?"Loading...":"Offline"):body())}</div>
    {["resources","tasks","overview"].includes(name)&&<button className="more" onClick={()=>open(name)}>View {name==="overview"?"all requests":name==="resources"?"models & skills":labels[name].toLowerCase()} &nbsp; &#8594;</button>}
  </section>
}

function Detail({view,close,focus}:{view:View;close:()=>void;focus?:string}){
  const dialog=useRef<HTMLDialogElement>(null);
  const {core,connected,evidence,evidenceRows}=useFridayStore();
  useEffect(()=>{
    const el=dialog.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  function section(title:string,list?:CoreRow[]){
    return <section><h3>{title}</h3>
      {!list?.length&&<small>{list?"Nothing here yet":connected?"Loading...":"Offline"}</small>}
      {rows(list).sort((a,b)=>Number(b.id===focus)-Number(a.id===focus)).map(r=>{
        const pending=rows(core.overview?.rows).find(x=>x.id===r.id&&x.kind===r.kind);
        return <article key={r.id}>
          <div><small>{safe(r.kind)} {r.status&&<span className="chip" data-state={r.status}>{safe(r.status)}</span>}</small>
          <strong>{safe(r.title)}</strong>{safe(r.detail)}</div>
          {r.kind==="suggestion"&&<div className="decision">
            <button disabled={!connected} onClick={()=>send({type:"rule_suggestion",choice:"propose",id:r.id})}>Send to Needs you</button>
            <button disabled={!connected} onClick={()=>send({type:"rule_suggestion",choice:"dismiss",id:r.id})}>Dismiss</button>
          </div>}
          {view==="insights"&&<InsightActions row={r}/>}
          {pending&&title!=="Lessons"&&<Decision row={pending}/>}
          {r.kind==="idea"&&<button disabled={!connected} onClick={()=>send({type:"dismiss_discovery",id:r.id})}>Dismiss</button>}
          {r.kind==="folder"&&<div>
            <button disabled={!connected} aria-pressed={!!r.discovery}
              onClick={()=>send({type:r.discovery?"disable_discovery":"enable_discovery",id:r.id})}>
              {r.discovery?"Disable discovery":"Enable discovery"}</button>
            <button disabled={!connected} onClick={()=>folder(r.id)}>Remove</button>
          </div>}
        </article>
      })}
    </section>
  }
  const data=view==="evidence"?undefined:core[view];
  return <dialog ref={dialog} className={"glass detail "+(view==="memory"?"library":view)} onCancel={e=>{e.preventDefault();close()}} aria-labelledby="detailTitle">
    <header><h2 id="detailTitle">{view==="memory"?"Memory":labels[view]}</h2><button onClick={close}>Close</button></header>
    <div className="scroll">
      {view!=="memory"&&(safe(data?.error)||safe(data?.notice))}
      {view==="insights"&&<>
        <p>Approve keeps a suggestion here while its source is relevant. Create task records it without starting work. Dismiss hides it.</p>
        <small>Based on recent chat themes, tasks, lessons and enabled discovery folders. Daily and weekly recaps appear with task activity.</small>
      </>}
      {view==="resources"&&<section>
        {data?.manager&&<Manager key={JSON.stringify(data.manager.preferences)} data={data} online={connected}/>}
        <h3>Model Manager</h3>
        <p>Add a trusted, single-file llama.cpp chat model to <strong>{data?.modelFolder||"Models"}</strong> and refresh. For vision, name its matching projector mmproj- followed by the complete model filename.</p>
        <p>{data?.modelVision?"Image input supported":"Text mode · window labels and accessible text available"} · Shared by desktop and phone</p>
        {data?.modelNotice&&<p role="status">{data.modelNotice}</p>}
        {data?.managedModel===false&&<p>Switching needs Lena’s own server. Close the shared server first, then start Lena with Start Lena.cmd.</p>}
        <button disabled={!connected} onClick={()=>send({type:"get_resources"})}>Refresh models</button>
        <small role="status">{!connected?" Reconnecting to Lena…":data?.models?.length===0?" No supported models found.":""}</small>
        {data?.models?.map(m=><article key={m.id}>
          <div style={{overflowWrap:"anywhere",minWidth:0}}><strong>{safe(m.title)}</strong>{safe(m.detail)}</div>
          {m.active?<span className="chip">Active</span>:<button disabled={!connected||data?.managedModel===false}
            onClick={()=>send({type:"switch_model",id:m.id})}>Switch &amp; save</button>}
        </article>)}
        <small>Switching keeps your conversation open. Inference pauses while the new model loads. A failed model check restores the previous selection. VRAM estimates assume full offload and 1.5 GiB overhead. Actual usage varies. Chat, tools and vision depend on model compatibility.</small>
      </section>}
      {view==="knowledge"&&<>
        <button disabled={!connected} onClick={()=>folder()}>+ Add folder</button>
        <p role="status">{safe(core.folders?.notice)||safe(core.folders?.error)}</p>
        <section><h3>Proactive Discovery</h3>
          <small>{safe(core.folders?.discoveryStatus) || "Waiting"} &middot; Up to two new ideas per day</small>
          <p>Enable discovery for a watched folder below. While idle, Lena checks indexed work markers and project file names and dates. Blender scenes stay closed.</p>
        </section>
        {!!core.folders?.ideas?.length && section("Ideas to explore",core.folders.ideas)}
        {section("Watched folders",core.folders?.rows??data?.folders)}
      </>}
      {view==="memory"&&<MemoryLibrary/>}
      {view==="rules"&&<>
        <p>Suggestions are inactive. Send a draft to Needs you to review its scope and run checks before activation.</p>
        {!!data?.suggestions?.length&&section("Suggested safeguards",data.suggestions)}
      </>}
      {view==="evidence"?<><p role="status">{safe(evidence)||"No notes or tools used"}</p>
        {!!evidenceRows.length&&section("Latest request",evidenceRows)}</>:view==="memory"?null:view==="knowledge"?<Sources/>:section(view==="insights"?"New insights":view==="overview"?"Decisions":"Details",data?.rows)}
      {view==="insights"&&!!data?.saved?.length&&section("Reviewed",data.saved)}
      {view==="rules"&&section("Recent decisions",data?.audit)}
      {view==="overview"&&<>{section("Lessons",core.lessons?.rows?.filter(r=>r.status!=="pending"))}{section("Skills",core.skills?.rows)}</>}
    </div>
  </dialog>
}

type CardActions={
  open:(key:View,id?:string)=>void;
  inspect:(view:"History"|"Latency")=>void;
};

export function useCards(){
  const [view,set]=useState<View|null>(null);
  const connected=useFridayStore(s=>s.connected);
  const [focus,setFocus]=useState<string>();
  function open(key:View,id?:string){
    setFocus(id);
    set(key);
    if(connected){
      if(key!=="evidence")send({type:"get_"+key});
      if(key==="knowledge")send({type:"get_folders"});
      if(key==="overview"){send({type:"get_lessons"});send({type:"get_skills"})}
    }
  }
  return {open,closeCards:()=>set(null),dialog:view&&<Detail focus={focus} view={view} close={()=>set(null)}/>};
}

export function CoreNav({graph,select,inspect,open,owner,manage}:CardActions & {owner:OwnerPage|null;manage:(page:OwnerPage)=>void;graph:boolean;select:(graph:boolean)=>void}){
  const core=useFridayStore(s=>s.core);
  const [menu,setMenu]=useState<string|null>(null);
  const nav=useRef<HTMLElement>(null);
  useEffect(()=>{
    if(!menu)return;
    function outside(e:PointerEvent){
      if(!nav.current?.contains(e.target as Node))setMenu(null);
    }
    document.addEventListener("pointerdown",outside);
    return ()=>document.removeEventListener("pointerdown",outside);
  },[menu]);

  function group(label:string,items:[View,string,number?][]){
    const expanded=menu===label;
    return <div className="navGroup">
      <button aria-expanded={expanded} aria-controls={"nav-"+label}
        onClick={()=>setMenu(expanded?null:label)}>{label}</button>
      <div className="navList" id={"nav-"+label} hidden={!expanded}>
        {items.map(([key,title,count])=><button key={key} onClick={()=>{setMenu(null);open(key)}}>
          {title}{!!count&&<b>{count}</b>}
        </button>)}
        {label==="Manage"&&<>
          <button onClick={()=>{setMenu(null);window.dispatchEvent(new Event("lena-cards"))}}>Dynamic Card Manager</button>
          <div className="ownerToolsLabel">Owner tools</div>
          {Object.entries({assistant:"Social Assistant",owner:"Owner Control",phone:"Phone Access Manager"}).map(([tool,title])=>
            <button key={tool} aria-pressed={owner===tool} onClick={()=>{setMenu(null);manage(tool as OwnerPage)}}>
              {title}
            </button>)}
        </>}
      </div>
    </div>;
  }

  return <nav className="coreNav" ref={nav} aria-label="Neural Core sections"
    onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))setMenu(null)}}
    onKeyDown={e=>{
      if(menu&&e.key==="Escape"){
        e.stopPropagation();
        nav.current?.querySelector<HTMLButtonElement>('[aria-expanded="true"]')?.focus();
        setMenu(null);
      }
    }}>
    <button aria-pressed={!owner&&!graph} onClick={()=>{setMenu(null);select(false)}}>Activity</button>
    <button aria-pressed={!owner&&graph} onClick={()=>{setMenu(null);select(true)}}>Neural graph</button>
    <button onClick={()=>{setMenu(null);inspect("History")}}>History</button>
    <button onClick={()=>{setMenu(null);inspect("Latency")}}>Latency</button>
    {group("Library",[
      ["memory","Memory"],["knowledge","Knowledge",core.knowledge?.counts?.sources],
      ["tasks","Tasks"],["insights","Insights",core.insights?.rows?.length]
    ])}
    {group("Manage",[["rules","Rules"],["overview","Skills & reviews"],["resources","Models"]])}
  </nav>;
}

export function Cards({open,inspect}:CardActions){
  return <aside className="telemetry">
      <button className="deckLink" onClick={()=>window.dispatchEvent(new Event("lena-cards"))}>▦　Cards <span>Manage →</span></button>
      <Card name="resources" open={open}/>
      <Card name="tasks" open={open}/>
      <Card name="overview" open={open}/>
      <button className="latencyLink" onClick={()=>inspect("Latency")}>First audio <strong><AudioTime/></strong></button>
    </aside>

}


function AudioTime(){
  const values=useFridayStore(s=>s.traces);
  const ms=values[values.length-1]?.time_to_first_audio_ms;
  return ms==null?"—":(ms/1000).toFixed(2)+" s";
}
