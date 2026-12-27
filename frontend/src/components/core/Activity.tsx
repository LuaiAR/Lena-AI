import {MemoryContext} from "./MemoryLibrary";
import {Steps} from "./Steps";
import {useEffect,useRef,useState} from "react";
import {useFridayStore} from "../../store";
import {sendBridgeMessage as send} from "../../bridge";

function Elapsed({start}:{start:number}){
  const [now,tick]=useState(Date.now);
  useEffect(()=>{const id=setInterval(()=>tick(Date.now()),1000);return ()=>clearInterval(id)},[]);
  const seconds=Math.max(0,Math.floor((now-start)/1000));
  return <time>{Math.floor(seconds/60)}m {String(seconds%60).padStart(2,"0")}s</time>;
}

function Orbit(){
  return <svg className="orbit" viewBox="-90 -60 180 120" aria-hidden="true">
    <defs><radialGradient id="coreLight"><stop stopColor="#ddffff"/><stop offset=".12" stopColor="#74dafa"/><stop offset=".4" stopColor="#9372ff" stopOpacity=".4"/><stop offset="1" stopColor="#8d61ff" stopOpacity="0"/></radialGradient></defs>
    <circle r="52" fill="url(#coreLight)"/>
    {[-32,0,32].map((degree,i)=><g key={degree} transform={"rotate("+degree+")"}>
      <ellipse rx="70" ry="20" fill="none" stroke={i===1?"#76e4fa":"#ba91ff"} strokeOpacity=".55"/>
      <circle cx={i===1?-70:70} r="3" fill={i===1?"#87eeff":"#cbacff"}/>
    </g>)}
  </svg>;
}

export function Activity(){
  const {activeTurn:turn,connected,steps,traces,activityId,activityNotice,characterState,approvals}=useFridayStore();
  const current=steps.find(row=>row.status==="running");
  const last=steps[steps.length-1];
  const scroll=useRef<HTMLDivElement>(null);
  const follow=useRef(true);
  useEffect(()=>{follow.current=true;if(scroll.current)scroll.current.scrollTop=0},[activityId]);
  useEffect(()=>{
    const el=scroll.current;
    if(turn && el && follow.current && !el.querySelector("details[open]"))el.scrollTop=el.scrollHeight;
  },[steps.length,turn]);
  const title=!connected?"Reconnecting":!turn?(last?"Latest activity":"Ready when you are"):turn.paused?"Paused":approvals.length?"Waiting for approval":
    current?current.tool.replace(/_/g," "):characterState==="speaking"?"Speaking":characterState==="working"?"Working":"Thinking";
  return <section className="activity glass" aria-label="Activity">
    <header className="activityHead">
      <div><small>{turn?"Current activity":"Activity"}</small><h2 aria-live="polite">{title}</h2></div>
      {turn?<div className="actions">
        <Elapsed start={turn.started}/>{!turn.retry&&<>
        <button onClick={()=>send({type:"turn.control",id:turn.id,action:turn.paused?"resume":"pause"})}>{turn.paused?"Resume":"Pause"}</button>
        {!turn.quiet&&!turn.paused&&<button onClick={()=>send({type:"turn.control",id:turn.id,action:"quiet"})}>Quiet</button>}
        <button className="stop-reply" onClick={()=>send({type:"chat_cancel",id:turn.id})}>Stop</button></>}
      </div>:<Orbit/>}
    </header>
    {turn&&!turn.paused&&<progress aria-label="In progress"/>}
    <div className="activityBody" ref={scroll} onScroll={e=>{
      const el=e.currentTarget;
      follow.current=el.scrollHeight-el.scrollTop-el.clientHeight<30;
    }}>
      <div className="activityLabel">Evidence <span>{steps.length} {steps.length===1?"action":"actions"}</span></div>
      {!turn&&<MemoryContext refsUsed={traces.find(t=>t.id===activityId)?.memories}/>}
      {activityNotice&&<p role="alert">{activityNotice}</p>}
      {!!steps.length&&<Steps rows={steps} retryTurn={connected&&!turn?activityId:undefined}/>}
      {!steps.length&&<p>{turn?"Waiting for the first action…":"Tool results and recovery attempts appear here. Open History to review earlier requests."}</p>}
    </div>
  </section>;
}
