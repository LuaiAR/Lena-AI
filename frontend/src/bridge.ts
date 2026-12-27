import { invoke } from "@tauri-apps/api/core";
import { clearReaction, reactToReply } from "./components/expression";
import { speechEvent } from "./components/speechMotion";
import { useFridayStore, type CharacterState } from "./store";

const BRIDGE_URL = "ws://127.0.0.1:8765";

let generation = 0;
let socket: WebSocket | null = null;
let reconnectTimer: number | null = null;

export function sendBridgeMessage(payload: Record<string, unknown>) {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify(payload));
  } else {
    console.warn("[Bridge] Cannot send – WebSocket not open");
  }
}

export async function connectBridge() {
  if (
    socket &&
    (socket.readyState === WebSocket.OPEN ||
      socket.readyState === WebSocket.CONNECTING)
  ) {
    return;
  }

  console.log("[Bridge] Connecting to", BRIDGE_URL);
  const attempt = ++generation;
  let token = import.meta.env?.DEV ? import.meta.env.VITE_BRIDGE_TOKEN : undefined;
  if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) {
    try {
      token = await invoke<string | null>("read_bridge_token") || token;
    } catch {
      console.warn("[Bridge] Local token unavailable");
    }
  }
  if (attempt !== generation) return;
  socket = new WebSocket(token ? BRIDGE_URL + "?token=" + encodeURIComponent(token) : BRIDGE_URL);

  socket.onopen = () => {
    console.log("[Bridge] Connected");
    useFridayStore.setState({connected:true});
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    // Ask for initial brain state as soon as we connect
    sendBridgeMessage({ type: "get_evidence" });
    sendBridgeMessage({ type: "get_brain_snapshot" });
  };

  socket.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data);
      const store = useFridayStore.getState();

      switch (data.type) {
        case "approval.request":
          store.enqueue(data);
          break;
        case "approval.resolved":
        case "approval.closed":
          store.resolve(data.id);
          break;
        case "globe.view":
          window.dispatchEvent(new CustomEvent("lena-view",{detail:data}));
          break;
        case "card.open":
          if(new URLSearchParams(location.search).get("view")==="brain"){
            window.dispatchEvent(new Event("lena-globe"));
            sendBridgeMessage({type:"get_resources"});
          }else{
            void import("@tauri-apps/api/webviewWindow").then(async({WebviewWindow})=>{
              const win=await WebviewWindow.getByLabel("brain");
              if(win){await win.show();await win.setFocus()}
              else new WebviewWindow("brain",{url:"index.html?view=brain&cards=globe",title:"Lena — Neural Core",width:1180,height:760,minWidth:900,minHeight:560,decorations:false,transparent:true,center:true});
            }).catch(()=>{});
          }
          break;
        case "memory.recalled":
          if(Array.isArray(data.ids))useFridayStore.setState({recalled:data.ids});
          break;
        case "turn.started":
          if (typeof data.id==="string") useFridayStore.setState({activeTurn:data,activityId:data.id,
            steps:Array.isArray(data.steps)?data.steps:[],activityNotice:"",evidenceRows:[],evidence:""});
          break;
        case "activity.step":
          if(data.step)store.updateStep(data.id,data.step);
          break;
        case "activity.notice":
          useFridayStore.setState({activityNotice:String(data.message||"")});
          break;
        case "turn.control":
          if (store.activeTurn && store.activeTurn.id===data.id)
            useFridayStore.setState({activeTurn:{...store.activeTurn,paused:data.action==="pause",
              quiet:data.action==="quiet"||store.activeTurn.quiet}});
          break;
        case "trace":
          if (data.payload?.id) store.recordTrace(data.payload);
          break;
        case "history":
          if (data.error) useFridayStore.setState({historyError:data.error});
          else if (Array.isArray(data.turns)) store.page(data.turns, data.has_more, data.before_id);
          break;
        case "voice_notice":
          if(typeof data.message==="string")window.dispatchEvent(new CustomEvent("lena-voice-notice",{detail:data.message}));
          break;
        case "speech_motion":
        case "speech_end":
          speechEvent(data);
          break;
        case "state":
          if (data.state === "thinking") clearReaction();
          if (data.state === "speaking" && typeof data.message === "string")
            reactToReply(data.message, true);
          if (data.state !== "speaking") speechEvent({ type: "speech_end" });
          if (data.state === "interrupted") {
            if (data.id) store.interrupt(data.id);
            store.setCharacterState("idle");
          } else store.setCharacterState(data.state==="paused" ? "working" : data.state as CharacterState);
          if (data.message) {
            store.setLastMessage(data.message);
          }
          break;

        case "mic_state":
          store.setMuted(!Boolean(data.enabled));
          break;

        case "insights": case "overview": case "tasks": case "lessons": case "rules": case "knowledge":
        case "skills": case "resources": case "memory": case "graph": case "folders":
          if (data.payload) store.setCore(data.type, data.payload);
          break;
        case "evidence": {
          if(store.activeTurn && data.id!==store.activeTurn.id) break;
          if(Array.isArray(data.receipts))useFridayStore.setState({steps:data.receipts,activityId:data.id});
          const notes = data.memories?.length ?? 0;
          const calls: {tool:string;status:string;detail?:string;attempt?:number}[]=data.receipts??[];
          const labels:Record<string,string>={success:"Succeeded",pending:"Pending approval",error:"Failed",blocked:"Blocked",cancelled:"Cancelled"};
          const evidenceRows=calls.map((r,i)=>({
            id:String(i),kind:r.attempt&&r.attempt>1&&calls[i-1]?.tool===r.tool&&calls[i-1]?.status!=="success"?"Retry "+(r.attempt-1):"Step "+(i+1),
            title:r.tool.replace(/_/g," "),status:labels[r.status]??r.status,detail:r.detail??""
          }));
          if(notes)evidenceRows.unshift({id:"notes",kind:"Context",title:notes===1?"1 saved note":notes+" saved notes",status:"Consulted",detail:"Retrieved as reference only."});
          const last=calls[calls.length-1];
          const failures=calls.filter(c=>c.status!=="success" && c.status!=="pending").length;
          const summary=last?last.tool.replace(/_/g," ")+" · "+(labels[last.status]??last.status)+
            (calls.length>1?" · "+calls.length+" calls"+(failures?" / "+failures+" unsuccessful":""):""):
            notes?notes+" saved notes":"No notes or tools used";
          useFridayStore.setState({evidenceVersion:store.evidenceVersion+1,evidence:summary,evidenceRows});
          break;
        }
        case "brain_snapshot":
          if (data.payload) {
            store.setBrainSnapshot(data.payload);
          }
          break;

        case "reply.delta":
        case "reply.done": {
          if (typeof data.id !== "string" || typeof data.text !== "string") break;
          const done = data.type === "reply.done";
          store.reply(data.id, data.text, done);
          if (done && data.text) {
            reactToReply(data.text, false);
            store.setLastMessage(data.text);
          }
          break;
        }
        case "chat_reply":
          if (data.id && store.chatHistory.some(entry => entry.turnId === data.id)) break;
          if (data.reply) {
            const reply = Array.isArray(data.parts) ? data.parts.join("") : String(data.reply);
            reactToReply(reply, false);
            store.addChatEntry({
              role: "assistant",
              text: reply,
              time: new Date().toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              }),
            });
            // Also show it in the speech bubble on the main character
            store.setLastMessage(reply);
          }
          break;

        default:
          // ignore unknown types for now
          break;
      }
    } catch (e) {
      console.warn("[Bridge] Bad message", e);
    }
  };

  const connection = socket;
  socket.onclose = () => {
    if (socket !== connection) return;
    useFridayStore.setState(state => ({
      connected: false, activeTurn:undefined, stream:{}, approvals:[],
      chatHistory: state.chatHistory.map(entry => entry.streaming ? {...entry, streaming: false, interrupted:true} : entry),
    }));
    clearReaction();
    speechEvent({ type: "speech_end" });
    useFridayStore.getState().setCharacterState("idle");
    console.log("[Bridge] Disconnected – retrying in 2s");
    socket = null;
    reconnectTimer = window.setTimeout(connectBridge, 2000);
  };

  socket.onerror = () => {
    // onclose will fire after this
  };
}

export function disconnectBridge() {
  generation++;
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (socket) {
    socket.close();
    socket = null;
  }
}
