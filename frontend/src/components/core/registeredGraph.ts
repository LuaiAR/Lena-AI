import type {GraphEdge, GraphNode, SkillInfo} from "../../store";
import {safe} from "./safe";

// Only project registry membership. No tool calls, descriptions or arguments.
export function registeredGraph(skills:SkillInfo[]){
  const nodes:GraphNode[]=[],edges:GraphEdge[]=[];
  const add=(id:string,type:string,label:string,source:string)=>{
    nodes.push({id,type,label,source,status:"verified",excerpt:"Registered "+type,updated_at:""});
  };
  const entries=skills.slice(0,50).filter(s=>s.name);
  if(!entries.length)return {nodes,edges};
  add("registry","registry","Lena","Skills");
  entries.forEach((skill,i)=>{
    const target="skill-"+i;
    add(target,"skill",safe(skill.name),"Lena");
    edges.push({source:"registry",target,type:"registered"});
  });
  // Round-robin keeps large skills from crowding smaller ones out.
  for(let j=0;j<50&&nodes.length<160;j++){
    entries.forEach((skill,i)=>{
      const label=safe(skill.tools?.[j]);
      if(!label||nodes.length>=160)return;
      const target="tool-"+i+"-"+j;
      add(target,"tool",label,safe(skill.name));
      edges.push({source:"skill-"+i,target,type:"provides"});
    });
  }
  return {nodes,edges};
}
