import {useEffect,useState} from "react";
import {useFridayStore} from "../../store";
import {sendBridgeMessage as send} from "../../bridge";

function request(...keys:string[]){
  if(document.hidden||!useFridayStore.getState().connected)return;
  keys.forEach(type=>send({type}));
}
function cards(){
  request("get_tasks","get_rules","get_knowledge","get_overview","get_insights");
}
export function useHud(suspended=false){
  const connected=useFridayStore(s=>s.connected);
  const [visible,setVisible]=useState(!document.hidden);
  useEffect(()=>{
    function visibility(){setVisible(!document.hidden)}
    document.addEventListener("visibilitychange",visibility);
    return ()=>document.removeEventListener("visibilitychange",visibility);
  },[]);
  useEffect(()=>{
    if(suspended||!visible||!connected)return;
    cards();
    request("get_resources","get_graph","get_folders");
    const fast=window.setInterval(()=>request("get_resources"),5000);
    const slow=window.setInterval(()=>{cards();request("get_brain_snapshot","get_folders")},30000);
    let debounce=0, graphTimer=0;
    let retryAt=0;
    const unsubscribe=useFridayStore.subscribe((current,previous)=>{
      if(current.core.resources!==previous.core.resources &&
        current.core.resources?.rows?.[2]?.status==="ready" &&
        current.core.graph?.deferred && Date.now()>=retryAt){
        retryAt=Date.now()+30000;
        request("get_graph");
      }
      if(current.evidenceVersion!==previous.evidenceVersion ||
         (current.core.memory!==previous.core.memory && current.core.memory?.rows) ||
         (current.core.folders!==previous.core.folders && current.core.folders?.notice)){
        clearTimeout(graphTimer);
        graphTimer=window.setTimeout(()=>request("get_graph"),500);
      }
      if(current.chatHistory!==previous.chatHistory||current.evidenceVersion!==previous.evidenceVersion){
        clearTimeout(debounce);
        debounce=window.setTimeout(cards,180);
      }
    });
    return ()=>{unsubscribe();clearTimeout(graphTimer);clearTimeout(debounce);clearInterval(fast);clearInterval(slow)};
  },[connected,visible,suspended]);
  return {visible,refresh:()=>{cards();request("refresh_graph","get_resources","get_folders","get_brain_snapshot")}};
}
