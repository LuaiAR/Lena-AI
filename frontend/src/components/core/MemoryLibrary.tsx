import {useEffect, useMemo, useState} from "react";
import {sendBridgeMessage as send} from "../../bridge";
import {useFridayStore, type CoreRow, type MemoryRef} from "../../store";
import "./memory.css";

const categories = ["user_note","preference","reply_style","project","decision","person","fact","temporary","general"];
const label = (value:string) => value.replace(/_/g," ").replace(/^./,c=>c.toUpperCase());
const archived = (row:CoreRow) => row.flags?.includes("Archived");
const needsReview = (row:CoreRow) => !archived(row) && !!row.flags?.length;

export function MemoryContext({refsUsed}:{refsUsed?:MemoryRef[]}){
  const rows = useFridayStore(s=>s.core.memory?.rows);
  if(!refsUsed?.length)return null;
  return <details className="memoryContext" onToggle={e=>{
    if(e.currentTarget.open)send({type:"get_memory"});
  }}>
    <summary>Memory context · {refsUsed.length}</summary>
    <small>Supplied to the model for this reply</small>
    {refsUsed.map(ref=>{
      const row=rows?.find(r=>r.version===ref.version);
      return <p key={ref.version}><b>{ref.reason}</b> · {row?label(row.detail)+" · "+row.title:
        rows?"This version has changed or is unavailable.":"Loading memory…"}</p>;
    })}
  </details>
}

export function MemoryLibrary(){
  const {connected,core:{memory,graph}}=useFridayStore();
  const [query,search]=useState("");
  const [filter,setFilter]=useState("");
  const [tab,select]=useState("Saved");
  const [draft,edit]=useState<{version?:string;content:string;category:string}|null>(null);
  const [pending,wait]=useState("");
  const [limit,show]=useState(30);
  const rows=memory?.rows??[];
  const options=[...new Set([...categories,...rows.map(r=>r.detail)])];
  const groups:Record<string,CoreRow[]>={
    Saved:rows.filter(r=>!archived(r)),
    Review:rows.filter(needsReview),
    Archived:rows.filter(archived)
  };
  const visible=groups[tab].filter(r=>(!filter||filter===r.detail) &&
    [r.title,r.detail,r.source,r.status].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const related=useMemo(()=>{
    const nodes=new Map(graph?.node_pages?.flat().map(n=>[n.id,n]));
    const links=new Map<string,string[]>();
    for(const edge of graph?.edge_pages?.flat()??[]){
      for(const [a,b] of [[edge.source,edge.target],[edge.target,edge.source]]){
        const node=nodes.get(b);
        if(!node||nodes.get(a)?.type!=="note")continue;
        const detail=node.type==="note"||node.type==="lesson"?node.excerpt:node.label;
        links.set(a,[...(links.get(a)??[]),label(node.type)+" · "+detail+" ("+edge.type+")"]);
      }
    }
    return links;
  },[graph]);

  useEffect(()=>{
    if(!pending)return;
    if(!connected||memory?.request===pending){
      wait("");
      if(memory?.request===pending && memory.notice)edit(null);
    }
  },[pending,memory,connected]);
  useEffect(()=>show(30),[tab,filter,query]);
  function change(action:string,version?:string){
    const request="m"+Date.now();
    wait(request);
    send({type:"memory_change",action,version,...draft,request});
  }
  const disabled=!connected||!!pending;
  return <div className="memoryLibrary">
    <div className="memoryTools">
      <div className="memoryLine">
        {Object.entries(groups).map(([name,list])=><button key={name} aria-pressed={tab===name}
          onClick={()=>select(name)}>{name} <span>{list.length}</span></button>)}
        <button className="addNote" disabled={disabled||!!draft}
          onClick={()=>edit({content:"",category:"user_note"})}>+ New memory</button>
      </div>
      <div className="memoryLine">
        <input type="search" aria-label="Search memories" placeholder="Search notes, sources or flags" value={query}
          onChange={e=>search(e.target.value)}/>
        <select aria-label="Filter category" value={filter} onChange={e=>setFilter(e.target.value)}>
          <option value="">All categories</option>
          {options.map(c=><option key={c} value={c}>{label(c)}</option>)}
        </select>
      </div>
      {draft&&<form onSubmit={e=>{e.preventDefault();if(!disabled)change(draft.version?"edit":"add")}}>
        <textarea autoFocus required maxLength={4000} rows={3} aria-label="Memory text" placeholder="What should Lena remember?"
          value={draft.content} onChange={e=>edit({...draft,content:e.target.value})}/>
        <div className="memoryLine">
          <select aria-label="Memory category" value={draft.category} onChange={e=>edit({...draft,category:e.target.value})}>
            {options.map(c=><option key={c} value={c}>{label(c)}</option>)}
          </select>
          <button type="button" disabled={!!pending} onClick={()=>edit(null)}>Cancel</button>
          <button disabled={disabled||!draft.content.trim()}>{draft.version?"Save changes":"Save memory"}</button>
        </div>
        {draft.category==="reply_style"&&<small>Use one style note for tone and format across conversations. Different style notes pause each other until reviewed.</small>}
      </form>}
      <div role="status">{!connected?"Offline":pending?"Saving…":memory?.error||memory?.notice}</div>
    </div>
    {tab==="Review"&&<p>Conflicting and flagged notes are paused. Edit or archive competing values to resume recall. Duplicate and age checks are reminders.</p>}
    {tab==="Archived"&&<p>Archived notes stay on this device and are excluded from recall.</p>}
    {!visible.length&&<p>{!memory?"Loading…":query||filter?"No matching memories.":tab==="Review"?"Nothing needs review.":tab==="Saved"?"Add a memory to get started.":"No archived notes."}</p>}
    {visible.slice(0,limit).map(row=><article key={row.version}>
      <div className="noteBody">
        <div className="noteMeta"><b>{label(row.detail)}</b> · {row.source} · {row.updated?.slice(0,10)}</div>
        <p>{row.title}</p>
        {needsReview(row)&&<small className="noteFlags">{row.status}</small>}
        {!!related.get(row.id)?.length&&<details>
          <summary>Connections · {related.get(row.id)?.length}</summary>
          {related.get(row.id)?.map((text,i)=><p key={i}>{text}</p>)}
        </details>}
      </div>
      <div className="noteActions">
        {!archived(row)&&row.editable&&<button disabled={disabled||!!draft} onClick={e=>{
          edit({version:row.version,content:row.title,category:row.detail});
          e.currentTarget.closest(".scroll")?.scrollTo(0,0);
        }}>Edit</button>}
        {row.flags?.some(f=>["Needs review","Check age"].includes(f))&&row.editable&&
          <button disabled={disabled||!!draft} onClick={()=>change("verify",row.version)}>Still correct</button>}
        <button disabled={disabled||!!draft} onClick={()=>change(archived(row)?"restore":"archive",row.version)}>
          {archived(row)?"Restore":"Archive"}</button>
      </div>
    </article>)}
    {visible.length>limit&&<button onClick={()=>show(limit+30)}>Show more</button>}
  </div>
}
