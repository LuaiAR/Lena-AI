import {useEffect,useRef,useState,type ReactNode,type FormEvent} from "react";
import {invoke} from "@tauri-apps/api/core";
import "./owner.css";

export type OwnerPage="assistant"|"owner"|"phone";
type Row=Record<string,any>;
type Run=(request:Row,success?:()=>void)=>void;
type Confirm=(title:string,details:string,request:Row,success?:()=>void)=>void;
type Props={data:Row;run:Run;confirm:Confirm};
const titles={assistant:"Social Assistant",owner:"Owner Control",phone:"Phone Access Manager"};
const when=(stamp:number)=>stamp?new Date(stamp*1000).toLocaleString():"When idle";
const fields=(e:FormEvent<HTMLFormElement>)=>{e.preventDefault();return Object.fromEntries(new FormData(e.currentTarget)) as Record<string,string>};
function Field({name,label,value="",hint="",type="text",required=false,wide=false,rows=0}:{name:string;label:string;value?:string|number;hint?:string;type?:string;required?:boolean;wide?:boolean;rows?:number}){
  const attrs={name,defaultValue:value,placeholder:hint,required,autoComplete:"off"};
  return <label className={wide?"wide":""}>{label}{rows?<textarea {...attrs} rows={rows}/>:<input {...attrs} type={type}/>}</label>
}
function Toggle({name,label,on=false}:{name:string;label:string;on?:boolean}){
  return <label className="ow-check"><input name={name} type="checkbox" defaultChecked={on}/>{label}</label>
}
function Ask({title,details,yes,no}:{title:string;details:string;yes:()=>void;no:()=>void}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{ref.current?.showModal()},[]);
  return <dialog className="ow-confirm" ref={ref} onCancel={no} aria-label={title}><h2>{title}</h2><p>{details}</p><div className="ow-row"><button autoFocus onClick={no}>Cancel</button><button className="primary" onClick={yes}>Confirm</button></div></dialog>
}
function Empty({children}:{children:ReactNode}){return <div className="ow-empty">{children}</div>}
export function OwnerWorkspace({page,close}:{page:OwnerPage;close:()=>void}){
  const [data,setData]=useState<Row|null>(null),[busy,setBusy]=useState(false);
  const [notice,setNotice]=useState(""),[error,setError]=useState("");
  const [ask,setAsk]=useState<{title:string;details:string;yes:()=>void}|null>(null);
  const loading=useRef(false);
  const run:Run=async(body,success)=>{
    if(loading.current)return;
    loading.current=true;setBusy(true);setError("");setNotice("");
    try{
      const reply=await invoke<Row>("owner_request",{page,body});
      setData(reply);setNotice(reply.result||(body.action==="list"?"":"Changes saved"));
      success?.();
    }catch(e){setError(typeof e==="string"?e:"Unable to reach the local service. Refresh to try again.")}
    finally{loading.current=false;setBusy(false)}
  };
  const confirm:Confirm=(title,details,body,success)=>setAsk({title,details,yes:()=>{setAsk(null);run(body,success)}});
  useEffect(()=>{run({action:"list"})},[]);
  useEffect(()=>{
    if(!data||error||busy||ask||data.advice)return;
    const t=setInterval(()=>{
      if(!document.hidden&&((data.job?.state==="running"||data.items?.some((r:Row)=>r.state==="writing"||r.state==="scheduled"&&r.due<=Date.now()/1000))||(!document.querySelector(".ow form:not(.hub-time)")&&!document.querySelector(".ow details[open]"))))run({action:"list"})
    },(data.job?.state==="running"||data.items?.some((r:Row)=>r.state==="writing"||r.state==="scheduled"&&r.due<=Date.now()/1000))?3000:30000);
    return ()=>clearInterval(t)
  },[data,error,busy,ask]);
  const Page={assistant:Assistant,owner:Goals,phone:Phones}[page];
  return <section className="ow glass" aria-label={titles[page]}>
    <div className="ow-row ow-head"><div><small>NEURAL CORE &nbsp; / &nbsp; MANAGE</small><h1>{titles[page]}</h1></div>
      <span className="ow-msg" role={error?"alert":"status"}>{error||(busy?"Working…":notice)}</span>
      <button disabled={busy} onClick={()=>run({action:"list"})}>Refresh</button><button onClick={close}>Back to dashboard</button>
    </div>
    <fieldset disabled={busy} className="ow-body">{data?<Page data={data} run={run} confirm={confirm}/>:<Empty>{error?"Choose Refresh to reconnect.":"Loading local settings…"}</Empty>}</fieldset>
    {ask&&<Ask {...ask} no={()=>setAsk(null)}/>}
  </section>
}

const phoneGroups=[
  ["Conversation",["shared_brain","Shared brain","With Sync and chat or voice, allow this phone to use the full desktop conversation, memory and PC tools. Desktop approvals still apply."],["chat","Text chat","Send messages to Lena and read replies."],["voice","Voice","Talk to Lena and receive spoken answers."],["sync","Sync","Sync supported library and conversation data."],["tasks","Tasks","Read tasks, progress and task alerts."]],
  ["Owner controls",["review_posts","Post review","Read, edit, approve and reject local drafts. No publishing or payment."],["autonomy","Autonomy","View goals and pause background work."]],
  ["Files and projects",["upload","Upload","Send files to the desktop."],["receive","Receive","Download shared files to this phone."],["analyze","Analysis","Submit supported analysis jobs and read results."],["projects","Projects","Use project workspaces on the PC."]],
  ["Personal tools",["memory","Memory","Read and update phone memory and preferences."],["drafts","Drafts","Prepare replies and summarize shared observations."],["alerts","Notification counts","Share counts by category with the desktop."]],
  ["Desktop information",["device","Device status","View desktop resources and connection activity."],["model_status","Model status","See local model information."]]
] as const;
type Phone={id:string;scopes:string[];connected?:number};
function PhoneCard({phone,confirm,latest}:{phone:Phone;confirm:Confirm;latest:boolean}){
  const {id,scopes,connected}=phone;
  const [selected,set]=useState(scopes);
  const added=selected.filter(k=>!scopes.includes(k)),removed=scopes.filter(k=>!selected.includes(k));
  const changed=!!(added.length||removed.length);
  const labels:Record<string,string>={};
  for(const [, ...items] of phoneGroups)for(const [key,label] of items)labels[key]=label;
  function toggle(key:string,on:boolean){
    const next=new Set(selected);
    if(on)next.add(key);else next.delete(key);
    set(Array.from(next).sort())
  }
  return <form className="ow-card" onSubmit={e=>{
    e.preventDefault();
    if(!changed)return;
    const names=(items:string[])=>items.map(k=>labels[k]||k).join(", ");
    const change=[added.length?"Enable · "+names(added):"",removed.length?"Disable · "+names(removed):""].filter(Boolean).join("\n");
    confirm(selected.length?"Update phone permissions?":"Pause all access for this phone?",id+"\n"+change+"\nThe phone will need to reconnect. In-progress actions may finish.",{action:"permissions",device:id,previous:scopes,scopes:selected})
  }}>
    <div className="ow-row"><h2>Phone · {id.slice(-8)}</h2>{latest&&connected?<em>Most recent connection</em>:null}<strong>{scopes.length?scopes.length+" enabled":"Paused"}</strong></div>
    <p>{connected?"Last connected · "+when(connected):"No recent connection recorded"}</p>
    <details><summary>Full device ID</summary><code>{id}</code></details>
    {phoneGroups.map(([group,...items])=><section key={group} className="phone-group"><h3>{group}</h3>
      <div className="ow-grid">{items.map(([key,label,help])=><label className="phone-choice" key={key}>
        <input type="checkbox" name={key} checked={selected.includes(key)} onChange={e=>toggle(key,e.target.checked)}/>
        <span><strong>{label}</strong><small>{help}</small></span>
      </label>)}</div></section>)}
    <div className="ow-row phone-save">
      <button className="primary" disabled={!changed}>Save permissions</button>
      <button type="button" disabled={!changed} onClick={()=>set(scopes)}>Reset</button>
      <button className="danger" type="button" disabled={!selected.length} onClick={()=>set([])}>Clear all</button>
      <small>{changed?selected.length+" selected · unsaved":"No pending changes"}</small>
    </div>
  </form>
}
function Phones({data,confirm}:Props){
  return <div className="ow-stack"><p>Match the device ID with Connect on your phone. Save changes for each phone separately. Clearing every permission pauses access until you grant it again.</p>
    {!data.devices.length&&<Empty>No paired devices. Pair your phone with the private desktop gateway first.</Empty>}
    {data.devices.map((phone:Phone,i:number)=><PhoneCard key={phone.id+phone.scopes.join()} phone={phone} latest={i===0} confirm={confirm}/>)}
  </div>
}


function Goals({data,run,confirm}:Props){
  const [adding,add]=useState(false);
  return <div className="ow-stack">
    <div className="ow-card"><div className="ow-row"><h2>{data.paused?"Background work paused":"Background work enabled"}</h2>
      <button onClick={()=>confirm(data.paused?"Resume background work?":"Pause background work?","This affects goals and schedules. Requests already sent cannot be recalled.",{action:"paused",on:!data.paused})}>{data.paused?"Resume all":"Pause all"}</button>
      <button className="primary" onClick={()=>add(!adding)}>{adding?"Cancel":"New goal"}</button></div>
      <label className="ow-check"><input type="checkbox" checked={data.ambient} onChange={e=>confirm("Change local activity context?","When enabled, Lena uses application names, file extensions and local resource alerts.",{action:"ambient",on:e.target.checked})}/>Local activity context and resource alerts</label>
    </div>
    {adding&&<form className="ow-card ow-grid" onSubmit={e=>{const f=fields(e);confirm("Authorize recurring reports?",f.goal+"\nEvery "+f.interval+" hours, up to "+f.runs+" reports."+(f.query?"\nPublic search query sent each run — "+f.query:""),{action:"create",...f,tasks:!!f.tasks},()=>add(false))}}>
      <Field wide required name="goal" label="Goal and success criteria" rows={3}/>
      <Field required name="interval" type="number" label="Hours between reports · 1–720" value={24}/>
      <Field required name="runs" type="number" label="Maximum reports · 1–90" value={7}/>
      <Field wide name="query" label="Optional public query sent to search providers each run" hint="Leave blank for local-only work"/>
      <Toggle name="tasks" label="Use open task titles locally"/>
      <button className="primary">Create goal</button>
    </form>}
    {!adding&&!data.goals.length&&<Empty>No recurring goals yet. Choose New goal to schedule your first local report.</Empty>}
    {data.goals.map((g:Row)=><article className="ow-card" key={g.id}>
      <div className="ow-row"><h2>{g.goal}</h2><em>{g.state}</em>{g.state!=="finished"&&<button onClick={()=>run({action:g.state==="paused"?"resume":"pause",id:g.id})}>{g.state==="paused"?"Resume":"Pause"}</button>}</div>
      <p>{g.completed} of {g.runs} reports · every {g.interval}h · {g.reliability}{g.state==="active"?" · Next "+when(g.due):""}</p>
      {g.error&&<p role="alert">{g.error}</p>}
      {g.query&&<p>Public search · {g.query}</p>}
      <details><summary>Guide the next run</summary><form key={g.feedback} onSubmit={e=>run({action:"feedback",id:g.id,...fields(e)})}><Field name="feedback" label="Owner feedback" value={g.feedback} rows={2}/><button>Save feedback</button></form></details>
      {[...g.history].reverse().map((r:Row)=><details key={r.time}><summary>{when(r.time)} · {r.plan}</summary><p>{r.work}</p><strong>Next step</strong><p>{r.next_step}</p><strong>Lesson</strong><p>{r.lesson}</p>{r.sources.map((s:string)=><p key={s}>{s}</p>)}</details>)}
    </article>)}
  </div>
}

function DraftCard({row,run,confirm}:{row:Row;run:Run;confirm:Confirm}){
  const [copy,edit]=useState<string>(row.text),[message,set]=useState("");
  const cmd=(action:string)=>({action,id:row.id,rev:row.rev});
  const name=row.platform+" · "+row.account;
  return <article className="ow-card">
    <div className="ow-row"><h2>{name}</h2><em>{row.state}</em></div>
    <p>{row.topic}</p>
    <small>{when(row.due)} · {row.left} remaining · every {row.hours}h after completion</small>
    {row.tip&&<p>{row.tip}</p>}
    {row.state==="review"&&<>
      <label>Exact post · {copy.length} characters<textarea rows={5} maxLength={1200} value={copy} onChange={e=>edit(e.target.value)}/></label>
      {copy!==row.text?<button className="primary" disabled={!copy.trim()} onClick={()=>run({...cmd("edit"),text:copy})}>Save for fresh review</button>:
      <button className="primary" onClick={()=>confirm("Approve this version for "+name+"?",copy+"\n\nManual sharing only. No publication or payment.",{...cmd("approve"),text:copy})}>Approve exact text</button>}
    </>}
    {row.state==="released"&&<>
      <p style={{whiteSpace:"pre-wrap"}}>{copy}</p>
      <p>Verify the signed-in account before you paste. Publication is manual.</p>
      <div className="ow-row">
        <button onClick={async()=>{try{await navigator.clipboard.writeText(copy);set("Copied")}catch{set("Select and copy the text above.")}}}>Copy approved text</button>
        <button onClick={()=>run(cmd("open"))}>Open {row.platform}</button>
        <button onClick={()=>run(cmd("reopen"))}>Review again</button>
      </div>
      {message&&<p>{message}</p>}
      <form onSubmit={e=>confirm("Mark this draft complete?",row.left>1?"Schedule the next draft for review.":"Close this plan.",{...cmd("finish"),...fields(e)})}>
        {row.left>1&&<Field name="feedback" label="Results for next draft (optional)" hint="Example: 14 replies, more questions about setup"/>}
        <button className="primary">Mark complete</button>
      </form>
    </>}
    <div className="ow-row">
      {["failed","review"].includes(row.state)&&<button onClick={()=>confirm("Regenerate draft?", "Replace this version using the local model.",cmd("retry"))}>Regenerate</button>}
      <button className="danger" onClick={()=>confirm("Reject and stop this plan?",name+" · Remove this draft and all remaining runs.",cmd("reject"))}>Reject and stop</button>
    </div>
  </article>
}

function Assistant({data,run,confirm}:Props){
  const [adding,show]=useState(false);
  return <div className="ow-stack">
    <div className="ow-card">
      <div className="ow-row"><h2>{data.items.filter((r:Row)=>r.state==="review").length} awaiting review</h2>
        <button className="primary" onClick={()=>show(!adding)}>{adding?"Cancel":"New plan"}</button></div>
      <p>Local model · Manual publishing · No spending</p>
      <p>{data.paused?"Paused in Owner Control.":"Lena prepares one draft at a time per account plan when idle."}</p>
    </div>
    {adding&&<form className="ow-card ow-grid" onSubmit={e=>{
      const f=fields(e);
      confirm("Schedule local drafts?",f.platform+" · "+f.account+"\n"+f.topic+"\n"+f.count+" drafts. Each needs separate review.",
        {...f,action:"create",due:f.due?Math.floor(new Date(f.due).getTime()/1000):0},()=>show(false))
    }}>
      <label>Platform<select name="platform">{data.platforms.map((p:string)=><option key={p}>{p}</option>)}</select></label>
      <Field name="account" label="Account label" required hint="@handle · no credentials"/>
      <Field name="topic" label="Topic, audience and tone" wide rows={3} required/>
      <Field name="count" type="number" value="3" label="Drafts (1–30)" required/>
      <Field name="hours" type="number" value="24" label="Interval in hours (1–720)" required/>
      <Field name="due" type="datetime-local" label="First draft · local time (blank for next idle period)" wide/>
      <button className="primary">Create plan</button>
    </form>}
    {!data.items.length&&!adding&&<Empty>Start a plan for a topic and account. Enable Post review in Phone Access Manager to approve from Android.</Empty>}
    {data.items.map((r:Row)=><DraftCard key={r.id+":"+r.rev} row={r} run={run} confirm={confirm}/>)}
  </div>
}
