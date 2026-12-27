import { create } from "zustand";

export type CharacterState =
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "working";

export interface SkillInfo {
  name: string;
  description: string;
  tools: string[];
}

export interface MemoryItem {
  id?: string | number;
  category?: string;
  content: string;
}

export interface BrainSnapshot {
  model: string;
  ollama_online: boolean;
  gpu: string;
  ram_percent: number;
  skills: SkillInfo[];
  limits: string[];
  memories: MemoryItem[];
}

export interface ChatEntry {
  turnId?: string;
  streaming?: boolean;
  interrupted?: boolean;
  role: "user" | "assistant";
  text: string;
  time: string;
}

export const panels = ["insights", "tasks", "lessons", "rules", "knowledge", "skills", "resources", "memory", "graph", "folders"] as const;
export type Panel = typeof panels[number];
export type MemoryRef = {version:string; reason:string};
export type CoreRow = {
  version?:string; flags?:string[]; editable?:boolean; source?:string; updated?:string;
  advice?:string; decision?:string; folder?:string; discovery?: boolean; id: string; title: string; detail: string; kind: string; status: string};
export type GraphNode = {topics?:string[];id: string; type: string; label: string; source: string; excerpt: string; status: string; updated_at: string};
export type GraphEdge = {source: string; target: string; type: string};
export type Preferences = {style:string;custom:string;humor:number;brief:boolean;routes:Record<string,string>};
export type Addon = {recipe?:{title:string;steps:string[]};id:string;repo:string;path:string;kind:string;enabled:boolean;rev:string;hash:string;preview:string;running:boolean};
export type Widget = {id:string;title:string;accent:string;kind:"metrics"|"counters"|"checklist"|"note";items:string[];values:(number|string)[];enabled:boolean;wide:boolean};
export type Payload = {
  deck?:Widget[]; cardNotice?:string;
  manager?:{vision?:string;preferences:Preferences;styles:string[];routes:string[];addons:Addon[]};
  request?:string; auto?:boolean; assumedId?:string;
  modelFolder?:string; managedModel?:boolean; modelNotice?:string; modelVision?:boolean;
  models?: {id:string; title:string; detail:string; active:boolean}[];
  suggestions?: CoreRow[];
  saved?: CoreRow[];
  ideas?: CoreRow[]; discoveryStatus?: string;
  next_title?: string; active?: number; pending?: number; ram_total?: number;
  rows?: CoreRow[]; audit?: CoreRow[]; folders?: CoreRow[]; proposals?: CoreRow[];
  counts?: {sources: number; chunks: number; flagged: number};
  node_pages?: GraphNode[][]; edge_pages?: GraphEdge[][];
  deferred?: boolean; error?: string; notice?: string;
};

export type ApprovalRequest = {
  id:string; tool:string; summary:string; reason:string; risk_reason:string;
  args:unknown; resolved_paths:Record<string,unknown>; cwd:string; command:string;
  expires_at:number; offer_session_allow:boolean; voice_confirm:boolean;
};
export type Trace = {
  memories?:MemoryRef[];
  id:string; endpoint_ms?:number; stt_ms?:number; prompt_build_ms?:number;
  ttft_ms?:number; time_to_first_audio_ms?:number; total_ms?:number;
  tools?:{ms:number}[]; note?:string;
};
export type Step = {
  seq?:number; purpose?:string; tool:string; status:string; detail?:string; attempt?:number;
  started?:number; ms?:number; input?:string; output?:string; advice?:string; exit_code?:number;
  retry_id?:string; retry_of?:number; recovered?:boolean;
};
export type HistoryRow = {id:number; ts:number; user:string; assistant:string; trace:Trace; receipts?:Step[]};

export type ActiveTurn = {id:string; started:number; paused:boolean; quiet?:boolean; retry?:boolean};
interface FridayStore {
  steps:Step[];
  activityId?:string;
  activityNotice:string;
  updateStep:(id:string,step:Step)=>void;
  activeTurn?: ActiveTurn;
  stream: Record<string,string>;
  approvals: ApprovalRequest[];
  traces: Trace[];
  history: HistoryRow[];
  hasMore: boolean;
  historyError: string;
  reply: (id:string, delta:string, done:boolean) => void;
  enqueue: (request:ApprovalRequest) => void;
  resolve: (id:string) => void;
  recordTrace: (trace:Trace) => void;
  page: (rows:HistoryRow[], more:boolean, before?:number) => void;
  interrupt: (id?:string) => void;
  connected: boolean;
  evidenceRows: CoreRow[];
  evidence: string;
  recalled?: string[];
  evidenceVersion: number;
  core: Partial<Record<Panel | "overview", Payload>>;
  setCore: (key: Panel | "overview", value: Payload) => void;
  characterState: CharacterState;
  setCharacterState: (state: CharacterState) => void;

  isMuted: boolean;
  setMuted: (muted: boolean) => void;
  toggleMute: () => void;

  lastMessage: string;
  setLastMessage: (msg: string) => void;

  brainSnapshot: BrainSnapshot | null;
  setBrainSnapshot: (snap: BrainSnapshot) => void;

  chatHistory: ChatEntry[];
  addChatEntry: (entry: ChatEntry) => void;
}

export const useFridayStore = create<FridayStore>((set) => ({
  steps:[],activityNotice:"",
  updateStep:(id,step)=>set(s=>{
    if(id!==s.activityId||!step.seq||step.seq<1||step.seq>100)return s;
    const steps=s.steps.slice();
    const index=steps.findIndex(r=>r.seq===step.seq);
    if(index<0)steps.push(step);
    else steps[index]=step;
    return {steps};
  }),
  stream: {}, approvals: [], traces: [], history: [], hasMore:false, historyError:"",
  reply: (id, delta, done) => set(s => {
    const stream = {...s.stream};
    const text = done ? delta : (stream[id] ?? "") + delta;
    if (done) delete stream[id];
    else stream[id] = text;
    const chatHistory = s.chatHistory.slice();
    const index = chatHistory.findIndex(m => m.turnId === id);
    if (index >= 0) chatHistory[index] = {...chatHistory[index], text, streaming:!done};
    else if (text || done) chatHistory.push({role:"assistant", turnId:id, text, streaming:!done,
      time:new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"})});
    return {stream, chatHistory:chatHistory.slice(-50)};
  }),
  interrupt: id => set(s => {
    const target = id ?? [...s.chatHistory].reverse().find(m => m.turnId)?.turnId;
    if (!target) return s;
    const stream = {...s.stream};
    delete stream[target];
    return {stream, chatHistory:s.chatHistory.map(m => m.turnId === target ?
      {...m, interrupted:true, streaming:false} : m)};
  }),
  enqueue: request => set(s => s.approvals.some(r=>r.id===request.id) ? s :
    {approvals:[...s.approvals,request]}),
  resolve: id => set(s => ({approvals:s.approvals.filter(r=>r.id!==id)})),
  recordTrace: trace => set(s => ({activeTurn:s.activeTurn?.id===trace.id?undefined:s.activeTurn,traces:[...s.traces.slice(-19),trace]})),
  page: (rows,hasMore,before) => set(s => {
    if (before && s.history[s.history.length-1]?.id !== before) return s;
    return {history:before ? [...s.history,...rows] : rows, hasMore, historyError:""};
  }),
  connected: false,
  evidenceRows: [],
  evidence: "",
  evidenceVersion: 0,
  core: {},
  setCore: (key, value) => set(s => ({core: {...s.core, [key]: value}})),
  characterState: "idle",
  setCharacterState: (state) => set({ characterState: state }),

  isMuted: true,
  setMuted: (muted) => set({ isMuted: muted }),
  toggleMute: () => set((s) => ({ isMuted: !s.isMuted })),

  lastMessage: "",
  setLastMessage: (msg) => set({ lastMessage: msg }),

  brainSnapshot: null,
  setBrainSnapshot: (snap) => set({ brainSnapshot: snap }),

  chatHistory: [],
  addChatEntry: (entry) =>
    set((s) => ({
      chatHistory: [...s.chatHistory.slice(-49), entry],
    })),
}));
