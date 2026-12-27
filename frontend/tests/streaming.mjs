import assert from "node:assert/strict";
import fs from "node:fs";
import { stripTypeScriptTypes } from "node:module";

function source(name, imports = {}) {
  let ts = fs.readFileSync("src/" + name + ".ts", "utf8");
  for (const [key, url] of Object.entries(imports)) {
    ts = ts.replace(JSON.stringify(key), JSON.stringify(url));
  }
  return "data:text/javascript;base64," + Buffer.from(stripTypeScriptTypes(ts)).toString("base64");
}

const store = source("store", {zustand: import.meta.resolve("zustand")});
const {useFridayStore} = await import(store);
const {connectBridge,disconnectBridge} = await import(source("bridge", {
  "@tauri-apps/api/core": import.meta.resolve("@tauri-apps/api/core"),
  "./store": store,
  "./components/speechMotion": source("components/speechMotion", {three: import.meta.resolve("three")}),
  "./components/expression": source("components/expression", {three: import.meta.resolve("three")}),
}));

let socket;
globalThis.WebSocket = class { constructor(url) { socket = this; this.url=url; } close() {} };
connectBridge();
const send = data => socket.onmessage({data: JSON.stringify(data)});
const history = () => useFridayStore.getState().chatHistory;
send({type:"turn.started",id:"active",started:123,paused:false});
send({type:"activity.step",id:"active",step:{seq:1,tool:"read_file",status:"running"}});
send({type:"activity.step",id:"other",step:{seq:2,tool:"ignored",status:"error"}});
send({type:"activity.step",id:"active",step:{seq:1,tool:"read_file",status:"error",detail:"File missing"}});
assert.equal(useFridayStore.getState().steps.length,1);
assert.equal(useFridayStore.getState().steps[0].detail,"File missing");
send({type:"evidence",id:"older",receipts:[]});
assert.equal(useFridayStore.getState().steps.length,1);
send({type:"turn.control",id:"other",action:"pause"});
assert.equal(useFridayStore.getState().activeTurn.paused,false);
send({type:"turn.control",id:"active",action:"pause"});
assert.equal(useFridayStore.getState().activeTurn.paused,true);
send({type:"turn.control",id:"active",action:"resume"});
assert.equal(useFridayStore.getState().activeTurn.paused,false);
send({type:"trace",payload:{id:"active"}});
assert.equal(useFridayStore.getState().activeTurn,undefined);
send({type:"reply.delta",id:"one",text:"Hel"});
send({type:"reply.delta",id:"one",text:"lo"});
assert.equal(history()[0].text,"Hello");
assert.equal(history()[0].streaming,true);
send({type:"reply.done",id:"one",text:"Hello!"});
send({type:"chat_reply",id:"one",reply:"Hello!"});
assert.equal(history().length,1);
assert.equal(history()[0].text,"Hello!");
assert.equal(history()[0].streaming,false);
send({type:"chat_reply",reply:"Legacy"});
assert.equal(history()[1].text,"Legacy");
console.log("Streaming, final replacement and legacy deduplication passed.");
send({type:"reply.delta",id:"two",text:"Partial"});
assert.equal(useFridayStore.getState().stream.two,"Partial");
send({type:"reply.done",id:"two",text:"Partial"});
send({type:"state",state:"interrupted",id:"two"});
assert.equal(history().at(-1).interrupted,true);
assert.deepEqual(useFridayStore.getState().stream,{});
for(const id of ["a","a","b"]) send({type:"approval.request",id});
assert.deepEqual(useFridayStore.getState().approvals.map(x=>x.id),["a","b"]);
send({type:"approval.resolved",id:"a"});
send({type:"approval.closed",id:"a"});
assert.equal(useFridayStore.getState().approvals[0].id,"b");
for(let i=0;i<25;i++)send({type:"trace",payload:{id:String(i)}});
assert.equal(useFridayStore.getState().traces.length,20);
assert.equal(useFridayStore.getState().traces[0].id,"5");
send({type:"history",turns:[{id:3},{id:2}],has_more:true});
send({type:"history",turns:[{id:1}],before_id:2,has_more:false});
assert.deepEqual(useFridayStore.getState().history.map(row=>row.id),[3,2,1]);
assert.equal(socket.url,"ws://127.0.0.1:8765");
disconnectBridge();
globalThis.window={__TAURI_INTERNALS__:{invoke:async command=>{
  assert.equal(command,"read_bridge_token");
  return "fake/token";
}}};
await connectBridge();
assert.equal(socket.url,"ws://127.0.0.1:8765?token=fake%2Ftoken");
console.log("Stop, approvals, trace ring, history paging and Tauri handoff passed.");
