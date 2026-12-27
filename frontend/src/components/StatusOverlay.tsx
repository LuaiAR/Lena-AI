import { useEffect, useState } from "react";
import { WebviewWindow } from "@tauri-apps/api/webviewWindow";
import { useFridayStore } from "../store";
import { sendBridgeMessage } from "../bridge";

const stateConfig: Record<
  string,
  { label: string; color: string; glow: string }
> = {
  idle: {
    label: "STANDBY",
    color: "#38bdf8",
    glow: "rgba(56, 189, 248, 0.35)",
  },
  listening: {
    label: "LISTENING",
    color: "#34d399",
    glow: "rgba(52, 211, 153, 0.45)",
  },
  thinking: {
    label: "PROCESSING",
    color: "#fbbf24",
    glow: "rgba(251, 191, 36, 0.45)",
  },
  speaking: {
    label: "SPEAKING",
    color: "#60a5fa",
    glow: "rgba(96, 165, 250, 0.55)",
  },
  working: {
    label: "EXECUTING",
    color: "#a78bfa",
    glow: "rgba(167, 139, 250, 0.45)",
  },
};

interface Props {
  walk: { enabled: boolean; toggle: () => void; error: string };
  vfx: boolean;
  toggleVfx: () => void;
  drag: () => void;
}

export function StatusOverlay({ walk, vfx, toggleVfx, drag }: Props) {
  const state = useFridayStore((s) => s.characterState);
  const lastMessage = useFridayStore((s) => s.lastMessage);
  const isMuted = useFridayStore((s) => s.isMuted);
  const toggleMute = useFridayStore((s) => s.toggleMute);
  const [notice,setNotice] = useState("");
  useEffect(()=>{
    let timer=0;
    const onNotice=(event:Event)=>{
      setNotice((event as CustomEvent<string>).detail);
      window.clearTimeout(timer);
      timer=window.setTimeout(()=>setNotice(""),4500);
    };
    window.addEventListener("lena-voice-notice",onNotice);
    return ()=>{window.removeEventListener("lena-voice-notice",onNotice);window.clearTimeout(timer)};
  },[]);
  const connected = useFridayStore(s => s.connected);
  const caption=connected ? (state==="speaking" ? lastMessage : notice) : "";
  const cfg = stateConfig[state] ?? stateConfig.idle;
  const status = connected ? cfg.label : "Disconnected";

  const handleMicToggle = () => {
    toggleMute();
    sendBridgeMessage({ type: "toggle_mic" });
  };

  const handleOpenCore = async () => {
    try {
      const existing = await WebviewWindow.getByLabel("brain");
      if (existing) {
        await existing.show();
        await existing.setFocus();
        return;
      }

      new WebviewWindow("brain", {
        url: "index.html?view=brain",
        title: "Lena — Neural Core",
        width: 1180,
        height: 760,
        minWidth: 900,
        minHeight: 560,
        resizable: true,
        decorations: false,
        transparent: true,
        center: true,
        alwaysOnTop: false,
        skipTaskbar: false,
      });
    } catch (err) {
      console.error("[StatusOverlay] Failed to open Neural Core:", err);
    }
  };

  const controls = [
    { name: "Avatar library", on: undefined, color: "#67e8f9", action: () => window.dispatchEvent(new Event("avatar-menu")) },
    { name: "Microphone", on: !isMuted, color: "#40edac", action: handleMicToggle },
    { name: "Neural Core", on: undefined, color: "#bd91ff", action: handleOpenCore },
    { name: "Idle effects", on: vfx, color: "#f8a5ea", action: toggleVfx },
    { name: "Desktop walk", on: walk.enabled, color: walk.error ? "#fb7185" : "#ffcd85",
      action: walk.toggle, error: walk.error },
  ];
  return (
    <>
    {caption&&<div className="lena-caption" role="status" aria-live="polite">{caption}</div>}
    <div className="lena-dots" role="group" aria-label="Lena controls">
      <style>{`
        .lena-caption {position:absolute;bottom:6%;left:50%;transform:translateX(-50%);
          z-index:23;width:max-content;max-width:calc(100% - 78px);box-sizing:border-box;
          padding:9px 13px;border:1px solid #bb9eff80;border-radius:15px;
          background:linear-gradient(135deg,#211633f2,#111327f2);color:#fff;
          font:500 14px/1.4 "Segoe UI",sans-serif;text-align:center;
          box-shadow:0 5px 16px #07041155;overflow-wrap:anywhere;pointer-events:none}
        .lena-dots {position:absolute;top:50%;right:8px;transform:translateY(-50%);flex-direction:column;
          display:flex;align-items:center;z-index:22}
        .lena-dots button,.lena-dots [role=status] {display:grid;place-items:center;
          width:30px;height:32px;cursor:pointer;padding:0;border:0;background:none;
          border-radius:50%;outline-offset:-3px}
        .lena-dots [role=status] {cursor:grab}
        .lena-dots span {width:9px;height:9px;border-radius:50%;background:currentColor;
          box-shadow:0 0 0 1.5px #101325bb,0 0 8px currentColor;transition:transform .15s}
        .lena-dots button[aria-pressed=false] span {background:#141832cc;
          box-shadow:inset 0 0 0 1.5px currentColor,0 0 0 1px #14183299}
        .lena-dots button:hover span,.lena-dots button:focus-visible span,
        .lena-dots [role=status]:hover span {transform:scale(1.4)}
        .lena-dots button:focus-visible {outline:1px solid white}
      `}</style>
      <div role="status" aria-label={status} style={{color: connected ? cfg.color : "#fb7185"}}
        title={`Drag Lena - ${status}${lastMessage ? "\n"+lastMessage : ""}`}
        onMouseDown={e => { if (e.button === 0) { e.preventDefault(); drag(); } }}>
        <span />
      </div>
      {controls.map(({ name, on, color, action, error }) =>
        <button key={name} type="button" aria-label={name} aria-pressed={on}
          title={error || (on === undefined ? name : name + (on ? " on" : " off"))}
          style={{color}} onClick={action}><span /></button>
      )}
    </div>
    </>
  );
}
