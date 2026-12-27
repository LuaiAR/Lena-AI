import type {Step} from "../../store";
import {sendBridgeMessage as send} from "../../bridge";

const labels:Record<string,string>={running:"Running",success:"Succeeded",error:"Failed",cancelled:"Cancelled",blocked:"Blocked",pending:"Awaiting approval",partial:"Partial"};
export function Steps({rows,retryTurn}:{rows:Step[];retryTurn?:string}){
  const count=rows.filter(row=>row.status==="success").length;
  const errors=rows.filter(row=>["blocked","error","cancelled"].includes(row.status)).length;
  return <div className="stepList">
    <div className="stepCount">{count} succeeded {errors>0&&<span> · {errors} unsuccessful</span>}</div>
    {rows.map((row,index)=>{
      const original=row.seq??index+1;
      const recovered=rows.some(next=>next.retry_of===original && next.recovered);
      const legacy=row.detail?.includes("Check the reply for details");
      return <details key={original} className="step" data-result={row.status}>
        <summary>
          <span className="stepNumber">{String(original).padStart(2,"0")}</span>
          <strong>{row.tool.replace(/_/g," ")}</strong>
          <small>{row.ms!=null?(row.ms<1000?row.ms+" ms":(row.ms/1000).toFixed(1)+" s"):""}</small>
          <span className="stepStatus">{row.recovered?"Recovered":labels[row.status]??row.status}</span>
        </summary>
        <div className="stepInfo">
          {row.purpose&&<b>{row.purpose}</b>}
          {row.started&&<time>{new Date(row.started).toLocaleTimeString()}</time>}
          <p>{legacy?"No diagnostic was saved for this older request.":row.detail??"Waiting for the tool to return."}</p>
          {row.retry_of&&<p>Retry of step {row.retry_of}{row.retry_of>=original?" from the previous turn":""}</p>}
          {!row.retry_of&&row.attempt!=null&&row.attempt>1&&<p>Call {row.attempt} to this tool</p>}
          {row.input&&<p>Input <code>{row.input}</code></p>}
          {row.output&&<p>Output <code>{row.output}</code></p>}
          {row.exit_code!=null&&<p>Exit code {row.exit_code}</p>}
          {row.advice&&!recovered&&<p className="stepAdvice">{row.advice}</p>}
          {recovered&&<p>Recovered in a later step.</p>}
          {retryTurn&&row.retry_id&&!recovered&&<button onClick={()=>send({type:"activity.retry",id:retryTurn,retry_id:row.retry_id})}>Retry read</button>}
        </div>
      </details>
    })}
  </div>;
}
