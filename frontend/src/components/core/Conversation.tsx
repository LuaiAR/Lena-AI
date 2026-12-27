import { useEffect, useRef, useState } from "react";
import { sendBridgeMessage as send } from "../../bridge";
import { useFridayStore } from "../../store";


export function Conversation() {
  const {chatHistory, addChatEntry, isMuted, connected, characterState} = useFridayStore();
  const streamingId = useFridayStore(s => Object.keys(s.stream)[0]);
  const active = useFridayStore(s=>s.activeTurn?.id) || streamingId || ["speaking", "thinking", "working"].includes(characterState);
  const [text, setText] = useState("");
  const [speak, setSpeak] = useState(()=>localStorage.getItem("lena.speakReplies")!=="off");
  useEffect(()=>{localStorage.setItem("lena.speakReplies",speak?"on":"off")},[speak]);
  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => { bottom.current?.scrollIntoView({block:"nearest"}); }, [chatHistory]);
  function submit() {
    const message = text.trim();
    if (!message || !connected) return;
    useFridayStore.setState({evidence:"Working…",evidenceRows:[]});
    addChatEntry({role:"user", text:message, time:new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})});
    send({type:"chat_message",text:message,speak});
    setText("");
  }
  return <>
    <header><span aria-hidden="true">&#10022;</span> Conversation
    </header>
    <div className="nc-log" role="log" aria-label="Conversation" tabIndex={0}>
      {!chatHistory.length && (connected?"Ready for your message":"Waiting for Lena...")}
      {chatHistory.slice(-50).map((m,i)=><div key={i} className={"bubble "+m.role}><span className="sr">{m.role==="user"?"You":"Lena"}</span>{m.text} {m.interrupted && <small className="interrupted">Interrupted</small>} <time>{m.time}</time></div>)}
      {characterState==="thinking" && !streamingId && <small>Thinking...</small>}
      <div ref={bottom}/>
    </div>
    <form className="nc-compose" onSubmit={e=>{e.preventDefault();submit();}}>
      <textarea aria-label="Message Lena" placeholder="Message Lena..." rows={1} value={text}
        onChange={e=>setText(e.target.value)} onKeyDown={e=>{
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault(); submit();
          }
        }}/>
      <footer>
        <button type="button" aria-pressed={!isMuted} disabled={!connected}
          onClick={()=>send({type:"toggle_mic"})}>{isMuted ? "Mic off" : "Mic on"}</button>
        <label><input type="checkbox" checked={speak} onChange={e=>setSpeak(e.target.checked)}/> Speak replies</label>
        <span className="nc-spacer"/>
        {active && connected && <button type="button" className="stop-reply" onClick={()=>send({type:"chat_cancel",id:streamingId || (typeof active==="string" ? active : undefined)})}>Stop</button>}

        <button className="nc-primary" disabled={!connected || !text.trim()} aria-label="Send"><svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><path d="M2 10 22 2l-7 20-4-8 7-8-9 7z"/></svg></button>
      </footer>
    </form>
  </>;
}
