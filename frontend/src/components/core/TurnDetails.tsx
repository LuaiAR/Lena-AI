import {MemoryContext} from "./MemoryLibrary";
import {Steps} from "./Steps";
import { useEffect, useRef } from "react";
import { sendBridgeMessage } from "../../bridge";
import { useFridayStore, type Trace } from "../../store";

const metrics = [
  ["Endpoint", "#65d9cc", 600, (t:Trace)=>t.endpoint_ms],
  ["STT", "#81bfff", 500, (t:Trace)=>t.stt_ms],
  ["Prompt", "#b79afa", 0, (t:Trace)=>t.prompt_build_ms],
  ["TTFT", "#f596cc", 1000, (t:Trace)=>t.ttft_ms],
  ["Tools", "#ffcb83", 0, (t:Trace)=>t.tools?.reduce((n,x)=>n+x.ms,0)],
  ["First audio", "#90d897", 2000, (t:Trace)=>t.time_to_first_audio_ms],
  ["Total", "#746d91", 0, (t:Trace)=>t.total_ms],
] as const;
function median(samples:number[]){
  samples.sort((a,b)=>a-b);
  const mid = Math.floor(samples.length/2);
  return samples.length ? (samples[mid]+samples[Math.floor((samples.length-1)/2)])/2 : undefined;
}
function duration(ms?:number){
  return ms == null ? "—" : Math.round(ms).toLocaleString()+" ms";
}

export function LatencyPanel(){
  const traces = useFridayStore(s=>s.traces);
  if(!traces.length) return <p>Waiting for a completed turn.</p>;
  const last = traces[traces.length-1];
  const total = last.total_ms || 0;
  const target = (t:Trace) => t.tools?.length ? 4000 : 2000;
  // First audio is cumulative. Mark its position instead of adding it to the stack.
  let remaining = total;
  return <>
    <h2>Last turn · {duration(total)}</h2>
    <div style={{position:"relative"}}>
      <div className="latency-bar" aria-label="Measured durations within the turn">
        {metrics.slice(0,5).map(([name,color,,read])=>{
          const width = Math.min(remaining, Math.max(0,read(last)??0));
          remaining -= width;
          return <span key={name} title={name+" · "+duration(read(last))}
            style={{background:color,width:(100*width/(total||1))+"%"}}/>;
        })}
      </div>
      {last.time_to_first_audio_ms!=null && total>0 && <span title="First audio" style={{
        position:"absolute",left:Math.min(100,last.time_to_first_audio_ms*100/total)+"%",
        height:22,top:-4,borderLeft:"3px solid #90d897"}}/>}
    </div>
    <small>Green marker shows first audio when available. Uncolored time includes generation and playback.</small>
    <table><thead><tr><th>Phase</th><th>Last</th><th>p50 · {traces.length} turns</th><th>Target</th></tr></thead>
      <tbody>{metrics.map(([name,color,goal,read])=>{
        const samples = traces.map(read).filter((n):n is number=>n!=null && Number.isFinite(n));
        const limit = name==="First audio" ? target(last) : goal;
        const cell = (n?:number)=><td style={{color:!limit||n==null?undefined:n<=limit?"#67e0bc":"#ffcb83"}}>{duration(n)}</td>;
        return <tr key={name}><td><span className="latency-key" style={{background:color}}/>{name}</td>
          {cell(read(last))}{cell(median(samples))}<td>{duration(limit||undefined)}</td></tr>;
      })}</tbody>
    </table>
    <p><small>TTFT measures time to first token. Audio targets are 2 seconds for plain turns and 4 seconds with tools.</small></p>
  </>;
}

function History(){
  const {history,hasMore,historyError,connected}=useFridayStore();
  useEffect(()=>{
    if(connected) sendBridgeMessage({type:"history_request",limit:25});
  },[connected]);
  const oldest = history[history.length-1]?.id;
  return <>
    {!connected && <p>Waiting for connection…</p>}
    {historyError && <p role="alert">{historyError}</p>}
    {connected && !history.length && !historyError && <p>No recorded turns yet.</p>}
    {history.map(row=><article key={row.id}>
      <time>{new Date(row.ts*1000).toLocaleString()}</time>
      <p><strong>You</strong> {row.user}</p>
      <p><strong>Lena</strong> {row.assistant} {row.trace?.note==="interrupted" && <small>Interrupted</small>}</p>
      <MemoryContext refsUsed={row.trace?.memories}/>
      {!!row.receipts?.length&&<details className="historySteps">
        <summary>Review {row.receipts.length} {row.receipts.length===1?"action":"actions"}</summary>
        <Steps rows={row.receipts}/>
      </details>}
    </article>)}
    {hasMore && <button disabled={!connected} onClick={()=>sendBridgeMessage({
      type:"history_request",before_id:oldest,limit:25})}>Load older turns</button>}
  </>;
}

export function TurnDetails({view,close}:{view:"History"|"Latency"; close:()=>void}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const dialog=ref.current!;
    dialog.showModal();
    return ()=>dialog.close();
  },[]);
  return <dialog ref={ref} className="lena-dialog" aria-label={view} onCancel={close}>
    <div className="dialog-heading"><strong>{view}</strong><button onClick={close}>Close</button></div>
    {view==="History"?<History/>:<LatencyPanel/>}
  </dialog>;
}
