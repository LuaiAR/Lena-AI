import {Deck} from "./core/Deck";
import {useEffect,useState} from "react";
import {TurnDetails} from "./core/TurnDetails";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { useFridayStore } from "../store";
import { Conversation } from "./core/Conversation";
import { Cards, CoreNav, useCards } from "./core/Cards";
import { Graph } from "./core/Graph";
import { safe } from "./core/safe";
import { useHud } from "./core/useHud";
import "./core/core.css";
import "./core/workspace.css";
import { Activity } from "./core/Activity";

import {OwnerWorkspace,type OwnerPage} from "./core/OwnerWorkspace";


function windowAction(action: "minimize" | "toggleMaximize" | "close") {
  void getCurrentWindow()[action]().catch(() =>
    console.warn("Window control unavailable")
  );
}

export function BrainDashboard() {
  const { characterState, connected, brainSnapshot: snap, activeTurn, steps, approvals } = useFridayStore();
  const [owner,manage]=useState<OwnerPage|null>(null);
  const { visible, refresh } = useHud(false);
  const [view, inspect] = useState<"History"|"Latency"|null>(null);
  const {open,dialog,closeCards}=useCards();
  const [deck,setDeck]=useState<"cards"|"globe"|null>(new URLSearchParams(location.search).get("cards")==="globe"?"globe":null);
  useEffect(()=>{
    function display(mode:"cards"|"globe"){manage(null);inspect(null);closeCards();setDeck(mode)}
    const cards=()=>display("cards"), globe=()=>display("globe");
    window.addEventListener("lena-cards",cards); window.addEventListener("lena-globe",globe);
    return ()=>{window.removeEventListener("lena-cards",cards);window.removeEventListener("lena-globe",globe)}
  },[]);
  const [graph,select] = useState(false);
  const model = safe(snap?.model);
  const state =
    approvals.length ? "review" : activeTurn?.paused ? "paused" :
    activeTurn && steps.some(s=>s.status==="running") ? "executing" :
    activeTurn && characterState==="idle" ? "working" :
    characterState === "idle"
      ? "standby"
      : characterState === "working"
        ? "executing"
        : characterState;

  return (
    <main className="nc">
      {/* Ambient glow layers */}
      <div className="nc-ambient" aria-hidden="true" />
      <div className="nc-grid" aria-hidden="true" />

      <header className="nc-bar" data-tauri-drag-region>
        <svg className="mark" viewBox="-24 -24 48 48" aria-hidden="true">
          {Array.from({length:8},(_,i)=><g key={i} transform={"rotate("+45*i+")"}>
            <path d="M0 -18 L13 13 L-18 0" fill="none" stroke="currentColor" opacity=".5"/>
            <circle cy="-18" r={i%2?2:3} fill="currentColor"/>
          </g>)}<circle r="5" fill="currentColor"/>
        </svg>
        <div className="nc-brand" data-tauri-drag-region>
          <strong data-tauri-drag-region>Lena</strong>
          <span data-tauri-drag-region>Neural Core</span>
        </div>

        <span className="spacer" data-tauri-drag-region />
        <CoreNav graph={graph} owner={owner} manage={page=>{setDeck(null);manage(page)}}
          select={next=>{setDeck(null);manage(null);select(next)}} inspect={inspect} open={v=>{setDeck(null);manage(null);open(v)}}/>
        <span className="spacer" data-tauri-drag-region />
        <div className="nc-status">
          <span className="chip clip">
            {model || "Model unavailable"}
          </span>
          <span className="chip">
            {connected && snap?.ollama_online ? "Server online" : "Server offline"}
          </span>
          <span className="chip accent" role="status">
            <i />
            {connected ? state : "Disconnected"}
          </span>
        </div>

        <div className="nc-window">
          <button
            aria-label="Minimize"
            title="Minimize"
            onClick={() => windowAction("minimize")}
          >
            &#8722;
          </button>
          <button
            aria-label="Maximize or restore"
            title="Maximize or restore"
            onClick={() => windowAction("toggleMaximize")}
          >
            &#9633;
          </button>
          <button
            aria-label="Close window"
            title="Close"
            onClick={() => windowAction("close")}
          >
            &#215;
          </button>
        </div>
      </header>

      {deck ? <Deck mode={deck} choose={setDeck}/> : owner ? <OwnerWorkspace key={owner} page={owner} close={()=>manage(null)}/> : <div className="hud workspace">
        <Cards open={open} inspect={inspect}/>
        {dialog}

        {graph ? <section className="hud-graph" aria-label="Neural graph">
          <Graph visible={visible} refresh={refresh} />
        </section> : <Activity/>}
        <section className="chat glass" aria-label="Chat with Lena">
          <Conversation/>
        </section>
      </div>}
      {view && <TurnDetails view={view} close={()=>inspect(null)}/>}
      <footer className="systemLine">{connected?"Local connection active":"Waiting for local connection"} &nbsp; &bull; &nbsp; Lena Neural Core</footer>
    </main>
  );
}
