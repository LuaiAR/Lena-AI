import {useEffect,useMemo,useRef,useState} from "react";
import {useFridayStore} from "../../store";
import {registeredGraph} from "./registeredGraph";
import {nodeTypes,nodeStyle,statusColors,mountGalaxy} from "./galaxy";
import {safe} from "./safe";

export function Graph({visible,refresh}:{visible:boolean;refresh:()=>void}){
  const recall=useFridayStore(s=>s.recalled);
  const graph=useFridayStore(s=>s.core.graph);
  const online=useFridayStore(s=>s.connected);
  const host=useRef<HTMLDivElement>(null);
  const engine=useRef<ReturnType<typeof mountGalaxy>|null>(null);
  const [spin,setSpin]=useState(true),[id,pick]=useState(""),[query,search]=useState("");
  const [hover,show]=useState(""),[failed,fail]=useState(false);
  const skills=useFridayStore(s=>s.brainSnapshot?.skills);
  const fallback=!!graph?.deferred&&!graph.node_pages?.some(page=>page.length);
  // Avoid remounting the renderer for identical periodic snapshots.
  const registry=fallback&&visible ? JSON.stringify(skills??[]) : "";
  const {nodes,edges}=useMemo(()=>registry ? registeredGraph(JSON.parse(registry)) : {
    nodes:graph?.node_pages?.flatMap(p=>p.slice(0,50)).slice(0,400)??[],
    edges:graph?.edge_pages?.flatMap(p=>p.slice(0,50)).slice(0,1200)??[]
  },[registry,graph]);
  const counts=useMemo(()=>{
    const totals=new Map<string,number>();
    for(const n of nodes)totals.set(n.type,(totals.get(n.type)??0)+1);
    return totals;
  },[nodes]);
  const node=nodes.find(n=>n.id===id);
  const results=nodes.filter(n=>safe(nodeStyle(n.type).label+" "+n.type+" "+n.label+" "+(n.topics??[]).join(" ")).toLowerCase().includes(query.trim().toLowerCase())).slice(0,50);
  useEffect(()=>{
    if(!visible||!host.current||!nodes.length||document.hidden)return;
    fail(false);
    try {
      engine.current=mountGalaxy(host.current,nodes,edges,pick,show,!!graph?.deferred);
    } catch {fail(true)}
    return ()=>{engine.current?.dispose();engine.current=null};
  },[graph,nodes,edges,visible]);
  useEffect(()=>{engine.current?.select(node?.id??"")},[node,visible,graph,nodes]);
  useEffect(()=>{engine.current?.highlight(recall??[])},[recall,visible,graph,nodes]);
  useEffect(()=>{engine.current?.setSpin(spin)},[spin,visible,graph,nodes]);
  useEffect(()=>{
    function key(e:KeyboardEvent){if(e.key==="Escape"&&!document.querySelector("dialog[open]")){pick("");search("")}}
    window.addEventListener("keydown",key);
    return ()=>window.removeEventListener("keydown",key);
  },[]);
  return <section className="galaxy" aria-label="Knowledge galaxy">
    <div className="sky" ref={host}/>
    <div className="graphTools">
      <strong>Neural galaxy <span>{recall?.length?recall.length+" retrieved":"Knowledge"}</span></strong>
      <input type="search" aria-label="Find a node" placeholder="Search galaxy" maxLength={200} value={query}
        onChange={e=>search(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&results[0]){pick(results[0].id);search("")}}}/>
      <button aria-pressed={spin} onClick={()=>setSpin(!spin)}>Spin {spin?"on":"off"}</button>
      <button disabled={!online} onClick={refresh}>Refresh</button>
    </div>
    {query && <div className="matches glass">{results.map(n=><button key={n.id} onClick={()=>{pick(n.id);search("")}}><i style={{color:nodeStyle(n.type).color}}/>{nodeStyle(n.type).label} / {safe(n.label)}</button>)}{!results.length&&"No matches"}</div>}
    <div className="hint">{safe(graph?.error)|| (failed?"3D unavailable. Use search.":graph?.deferred?(safe(hover)||(nodes.length?(fallback?"Registered skills and tools":"Cached graph") + " / Full refresh when ready":"Waiting for resources to load the graph")):!nodes.length?(graph?"No nodes yet":online?"Loading galaxy...":"Waiting for connection"):safe(hover))}</div>
    {node&&<article className="pop glass">
      <button className="close" aria-label="Clear selection" onClick={()=>pick("")}>Close</button>
      <small><i style={{color:nodeStyle(node.type).color}}/>{nodeStyle(node.type).label} / <span style={{color:statusColors[node.status]}}>{safe(node.status)}</span></small>
      {recall?.includes(node.id)&&<strong>Retrieved for this turn</strong>}
      <h3>{safe(node.label)}</h3><div>{safe(node.source)}</div>{safe(node.excerpt)}
      <div>{node.topics?.map(t=><button key={t} onClick={()=>search(t)}>#{t}</button>)}</div>
      {edges.filter(e=>e.source===node.id||e.target===node.id).slice(0,4).map(e=>{
        const peer=nodes.find(n=>n.id===(e.source===node.id?e.target:e.source));
        return peer?<div key={peer.id+e.type}><button onClick={()=>pick(peer.id)}>{e.type} · {safe(peer.label)}</button></div>:null
      })}
    </article>}
    <div className="legend" aria-label="Node types">
      {[...nodeTypes].map(([type,{label,color}])=>type==="registry"&&!counts.has(type)?null:
        <span key={type} title={label+" / "+(counts.get(type)??0)}><i style={{color}}/>{label} {counts.get(type)??0}</span>)}
      <b>{nodes.length} nodes</b>
    </div>
  </section>
}
