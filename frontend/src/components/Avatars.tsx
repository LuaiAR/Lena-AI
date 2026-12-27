import {useEffect, useState, useLayoutEffect} from "react";
import {Quaternion, Vector3} from "three";
import {useFrame} from "@react-three/fiber";
import {loadAvatar, release, type Avatar} from "./avatarRig";

export function Imported({avatar,speaking}:{avatar:Avatar;speaking:boolean}){
  // A static humanoid can have a horizontal bind pose and no animation clips.
  // Rotate in world space once, preserving already relaxed or posed arms.
  useLayoutEffect(()=>{
    const {bones,root}=avatar;
    const saved=Object.values(bones).map(bone=>({bone,rotation:bone.quaternion.clone()}));
    const position=(name:string)=>bones[name].getWorldPosition(new Vector3());
    root.updateMatrixWorld(true);
    for(const side of ["L","R"]){
      const name=side+"UpperArm",arm=bones[name],elbow=side+"Forearm";
      if(!arm?.parent||!bones[elbow])continue;
      const axis=position(elbow).sub(position(name)).normalize();
      if(Math.abs(axis.x)<.88)continue;
      const target=new Vector3(Math.sign(axis.x)*.24,-1,.055).normalize();
      const parent=arm.parent.getWorldQuaternion(new Quaternion());
      const delta=new Quaternion().setFromUnitVectors(axis,target);
      arm.quaternion.premultiply(parent.clone().invert().multiply(delta).multiply(parent));
    }
    const head=bones.Head,rest=head.quaternion.clone();
    const start=performance.now();
    const motion=()=>{
      const t=(performance.now()-start)/1000;
      head.quaternion.copy(rest);
      head.rotateY(.055*Math.sin(t*1.2));
      head.rotateX(.02*Math.sin(t*1.75));
    };
    root.userData.lenaMotion=motion;
    return ()=>{
      delete root.userData.lenaMotion;
      saved.forEach(({bone,rotation})=>bone.quaternion.copy(rotation));
    };
  },[avatar]);
  useFrame(()=>{
    avatar.root.userData.lenaMotion?.();
    avatar.face(Date.now(),speaking);
  });
  return <primitive object={avatar.root} dispose={null}/>;
}

function library<T>(op:(store:IDBObjectStore)=>IDBRequest<T>):Promise<T>{
  return new Promise((resolve,reject)=>{
    const db=indexedDB.open("lena.avatars",1);
    db.onupgradeneeded=()=>db.result.createObjectStore("files");
    db.onerror=()=>reject(db.error);
    db.onsuccess=()=>{
      const tx=db.result.transaction("files","readwrite");
      tx.onabort=()=>reject(tx.error);
      try{
        const req=op(tx.objectStore("files"));
        tx.oncomplete=()=>resolve(req.result);
      }catch(e){reject(e);}
      finally{db.result.close();}
    };
  });
}
export function AvatarLibrary({select}:{select:(a:Avatar|null)=>void}){
  const [open,show]=useState(false),[names,list]=useState<string[]>([]);
  const [active,set]=useState(""),[message,note]=useState(""),[busy,lock]=useState(false);
  useEffect(()=>{
    const toggle=()=>show(v=>!v);
    window.addEventListener("avatar-menu",toggle);
    library(s=>s.getAllKeys()).then(keys=>list(keys.map(String))).catch(()=>note("Library unavailable."));
    return ()=>window.removeEventListener("avatar-menu",toggle);
  },[]);
  async function choose(name:string,file?:File){
    lock(true); note("Checking model…");
    try{
      const model=await loadAvatar(file??await library(s=>s.get(name)));
      if(file){
        try{await library(s=>s.add(file,name));list(old=>[...old,name]);}
        catch(e){release(model.root);throw e;}
      }
      select(model);set(name);note(model.report);
    }catch(e){note(e instanceof Error?e.message:"Could not load this model.");}
    finally{lock(false);}
  }
  if(!open)return null;
  return <section className="avatar-library" aria-label="Avatar library">
    <style>{`
      .avatar-library{position:absolute;right:44px;top:15%;width:min(280px,75%);max-height:65%;overflow:auto;
        color:#f5f4ff;background:#15162af7;padding:16px;border:1px solid #8587af66;border-radius:18px;
        z-index:30;font:14px/1.5 Segoe UI,sans-serif;box-sizing:border-box;pointer-events:auto}
      .avatar-library button{font:inherit;color:inherit;border:1px solid transparent;background:#ffffff0c;
        border-radius:9px;padding:7px 10px;cursor:pointer;overflow-wrap:anywhere}
      .avatar-library button[aria-pressed=true]{background:#234449;border-color:#6fe5da}
      .avatar-library button:disabled{opacity:.6}
      .avatar-library fieldset{display:grid;gap:6px;border:none;margin:12px 0;padding:0;min-width:0}
      .avatar-library small{display:block;color:#c6cbdf;overflow-wrap:anywhere}
    `}</style>
    <button style={{float:"right"}} aria-label="Close library" onClick={()=>show(false)}>×</button>
    <strong>Avatar library</strong>
    <fieldset disabled={busy}>
      <button aria-pressed={!active} onClick={()=>{select(null);set("");note("");}}>Lena · Orb</button>
      {names.map(name=><button key={name} aria-pressed={active===name} onClick={()=>choose(name)}>{name}</button>)}
      <button style={{background:"#6254b6"}} onClick={e=>e.currentTarget.nextElementSibling instanceof HTMLInputElement && e.currentTarget.nextElementSibling.click()}>＋ Import avatar</button>
      <input hidden type="file" accept=".glb,.vrm,.fbx,.gltf" onChange={e=>{
        const f=e.target.files?.[0];e.target.value="";
        if(f){let name=f.name,i=2;while(names.includes(name))name=f.name+" ("+(i++)+")";void choose(name,f);}
      }}/>
    </fieldset>
    <small role="status">{message}</small>
    <small style={{marginTop:10}}>GLB, VRM, FBX or glTF with embedded assets. Saved locally. Lena starts with the orb.</small>
  </section>;
}
