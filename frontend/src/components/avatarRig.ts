import { Box3, Group, LoadingManager, Mesh, Object3D, Quaternion, Vector3, Texture, SkinnedMesh } from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { FBXLoader } from "three/examples/jsm/loaders/FBXLoader.js";
import { weightsAt } from "./speechMotion";

const clean = (s:string) => s.toLowerCase().replace(/[^a-z0-9]/g,"").replace(/^(mixamorig\d*|bip001|jbip[c]?)/,"");
export function release(root:Object3D) {
  root.traverse(n=>{
    if (!(n instanceof Mesh)) return;
    n.geometry.dispose();
    if(n instanceof SkinnedMesh) n.skeleton?.dispose();
    for(const m of [n.material].flat()){
      for(const v of Object.values(m)) if(v instanceof Texture) { v.dispose(); v.image?.close?.(); }
      m.dispose();
    }
  });
}
export async function loadAvatar(file:File) {
  if(file.size>256*1024*1024) throw Error("Choose a model under 256 MB.");
  const manager=new LoadingManager().setURLModifier(url=>{
    if(!/^(data:|blob:)/i.test(url)) throw Error("Embed all textures and buffers in the model.");
    return url;
  });
  const bytes=await file.arrayBuffer();
  const nodes:Record<string,Object3D>={};
  let scene:Object3D;
  if(/\.fbx$/i.test(file.name)) scene=new FBXLoader(manager).parse(bytes,"");
  else {
    const gltf=await new GLTFLoader(manager).parseAsync(bytes,"");
    scene=gltf.scene;
    const ext=gltf.parser.json.extensions;
    const human=ext?.VRMC_vrm?.humanoid?.humanBones;
    scene.traverse(n=>{
      const id=gltf.parser.associations.get(n)?.nodes;
      if(id===undefined)return;
      const key=Object.keys(human??{}).find(k=>human[k].node===id)
        ??ext?.VRM?.humanoid?.humanBones?.find((b:{node:number})=>b.node===id)?.bone;
      if(key)nodes[clean(key)]=n;
    });
  }
  try { return prepare(scene,nodes,file.name); }
  catch(e){release(scene);throw e;}
}
export function prepare(scene:Object3D,nodes:Record<string,Object3D>={},filename="") {
  const root=new Group(), pivot=new Group();
  root.add(pivot); pivot.add(scene);
  const bones:Record<string,Object3D>={};
  const lips:Array<(w:number[])=>void>=[], blinks:Array<(v:number)=>void>=[];
  let skin=false;
  scene.traverse(n=>{
    if(n instanceof SkinnedMesh) skin=true;
    if(n.type==="Bone") nodes[clean(n.name)]??=n;
    if(!(n instanceof Mesh))return;
    n.frustumCulled=false; n.castShadow=true;
    const values=n.morphTargetInfluences;
    if(!values)return;
    for(const [name,i] of Object.entries(n.morphTargetDictionary??{}) as [string,number][]){
      const k=clean(name).replace(/^(fclmth|fcleye|mouth|viseme|vrcv|blendshapes)/,"");
      if(/^(blink|eyeblink)(left|right|l|r)?$/.test(k)) blinks.push(v=>values[i]=v);
      const channel=[/^(aa|a|ah)$/, /^(e|ee|eh)$/, /^(o|oh|ouo)$/, /^(u|ou|uu)$/, /^(i|ih|ii)$/].findIndex(r=>r.test(k));
      if(channel>=0) lips.push(w=>values[i]=channel===0?Math.max(w[0],w[4]??0,w[6]??0,w[7]??0):channel===4?w[5]??0:w[channel]);
      else if(/^(jawopen|open|mopen|mopensmall)$/.test(k)) lips.push(w=>values[i]=Math.max(...w));
    }
  });
  function map(key:string,...aliases:string[]){
    const hit=[key,...aliases].map(a=>nodes[clean(a)]).find(Boolean);
    if(hit)bones[key]=hit;
  }
  map("Pelvis","hips"); map("Spine"); map("Spine1","chest"); map("Spine2","upperChest");
  map("Neck"); map("Head");
  for(const side of ["L","R"]){
    const s=side==="L"?"left":"right";
    map(side+"Clavicle",s+"Shoulder",side+"shoulder");
    map(side+"UpperArm",s+"UpperArm",s+"Arm","upperarm"+side);
    map(side+"Forearm",s+"LowerArm",s+"Forearm",side+"lowerarm","lowerarm"+side);
    map(side+"Hand",s+"Hand","hand"+side);
    map(side+"Thigh",s+"UpperLeg",s+"UpLeg",side+"upperleg","thigh"+side);
    map(side+"Calf",s+"LowerLeg",s+"Leg",side+"lowerleg","calf"+side);
    map(side+"Foot",s+"Foot","foot"+side);
  }
  if(!skin||!bones.Head||!bones.Pelvis||!bones.LUpperArm||!bones.RUpperArm)
    throw Error("Needs a skinned humanoid with hips, head and both upper arms.");
  const pos=(o:Object3D)=>o.getWorldPosition(new Vector3());
  if(pos(bones.LUpperArm).x<pos(bones.RUpperArm).x)pivot.rotation.y=Math.PI;
  pivot.updateMatrixWorld(true);
  const box=new Box3().setFromObject(pivot,true), height=box.max.y-box.min.y;
  if(!Number.isFinite(height)||height<=0) throw Error("Invalid model bounds.");
  pivot.scale.setScalar(1.83/height);
  pivot.position.set(-(box.min.x+box.max.x)/2,-box.min.y,-(box.min.z+box.max.z)/2).multiplyScalar(pivot.scale.x);
  root.updateMatrixWorld(true);
  const jaw=nodes.jaw, rest=jaw?.quaternion.clone();
  const report=Object.keys(bones).length+"/20 body joints · "+(lips.length?"Lip sync":jaw?"Jaw sync":"No mouth controls")+(blinks.length?" · Blink":"");
  return {root,bones,filename,report,face(now:number,speaking:boolean){
    const w=speaking?weightsAt(now):[0,0,0,0];
    lips.forEach(f=>f(w));
    if(!lips.length&&jaw){jaw.quaternion.copy(rest);jaw.rotateX(.25*Math.max(...w));}
    blinks.forEach(f=>f(Math.max(0,1-Math.abs(now%3900-100)/95)));
  }};
}
export type Avatar=ReturnType<typeof prepare>;

// Copy world-space motion relative to each skeleton's bind pose. Align limb
// directions first so an A-pose and a T-pose share the same reach.
export function retarget(source:Object3D,avatar:Avatar){
  source.updateMatrixWorld(true);
  const world=(o:Object3D)=>o.getWorldQuaternion(new Quaternion());
  const dir=(a:Object3D,b:Object3D)=>b.getWorldPosition(new Vector3()).sub(a.getWorldPosition(new Vector3())).normalize();
  const links=Object.entries(avatar.bones).map(([key,target])=>{
    const from=source.getObjectByName("Bip001"+key)!;
    const next=({UpperArm:"Forearm",Forearm:"Hand",Thigh:"Calf",Calf:"Foot"} as Record<string,string>)[key.slice(1)];
    const child=next&&avatar.bones[key[0]+next];
    const bind=world(target);
    if(child)bind.premultiply(new Quaternion().setFromUnitVectors(dir(target,child),dir(from,source.getObjectByName("Bip001"+key[0]+next)!)));
    const offset=world(from).invert().multiply(bind);
    let depth=0; target.traverseAncestors(()=>depth++);
    return {from,target,offset,depth};
  }).sort((a,b)=>a.depth-b.depth);
  const q=new Quaternion(),parent=new Quaternion();
  return ()=>{
    for(const {from,target,offset} of links){
      target.parent!.getWorldQuaternion(parent).invert();
      target.quaternion.copy(parent.multiply(from.getWorldQuaternion(q)).multiply(offset));
    }
  };
}

// Blender supplies the arm pose in rig coordinates. Keep the original wrist
// and finger hierarchy in idle, and align the palm to Lena for other clips.
function authoredArms(avatar: Avatar) {
  const data = avatar.root.getObjectByName("Avatar")?.userData;
  if (!data?.LGesture) return;
  function read(key: string) {
    const v = data?.[key];
    if (Array.isArray(v) && v.length === 4 && v.every(Number.isFinite))
      return new Quaternion().fromArray(v).normalize();
  }
  const arms: Array<{upper:Object3D, elbow:Object3D, wrist:Object3D,
    shoulder:Quaternion, forearm:Quaternion, hand:Quaternion, gesture:Quaternion}> = [];
  for (const side of ["L", "R"]) {
    const [upper, elbow, wrist] = ["UpperArm", "Forearm", "Hand"].map(k=>avatar.bones[side+k]);
    const shoulder = read(side+"UpperArmRest"), forearm = read(side+"ForearmRest");
    const hand = read(side+"HandRest"), gesture = read(side+"Gesture");
    if (!upper || !elbow || !wrist || !shoulder || !forearm || !hand || !gesture) return;
    arms.push({upper, elbow, wrist, shoulder, forearm, hand, gesture});
  }
  let amount = 0;
  const local = new Quaternion();
  return (idle: boolean, dt: number) => {
    amount = Math.max(0, Math.min(1, amount + (idle ? 1 : -1) * dt / .4));
    const t = amount * amount * (3 - 2 * amount);
    for (const a of arms) {
      a.wrist.quaternion.multiply(a.gesture);
      if (!t) continue;
      a.upper.parent!.getWorldQuaternion(local).invert().multiply(a.shoulder);
      a.upper.quaternion.slerp(local, .94*t);
      a.elbow.quaternion.slerp(a.forearm, t);
      a.wrist.quaternion.slerp(a.hand, t);
    }
  };
}


// Apply absolute world-space offsets after retargeting, before desktop heading.
// Each frame starts from the untouched clip, so the offsets never accumulate.
export function idleArms(avatar: Avatar, filename: string) {
  const authored = authoredArms(avatar);
  if (authored) return authored;
  const dalia = /^Dalia\.glb$/i.test(filename);
  if (!dalia && !/^Foxy\.glb$/i.test(filename)) return () => {};
  const z = new Vector3(0, 0, 1), y = new Vector3(0, 1, 0);
  const inverse = new Quaternion(), q = new Quaternion(), rotation = new Quaternion();
  const arms = ["L", "R"].map((side, i) => ({
    sign: i ? -1 : 1,
    upper: avatar.bones[side+"UpperArm"],
    elbow: avatar.bones[side+"Forearm"],
    wrist: avatar.bones[side+"Hand"],
    handPose: new Quaternion()
  })).filter(a => a.upper && a.elbow && a.wrist);
  let amount = 0;
  return (idle: boolean, dt: number) => {
    amount = Math.max(0, Math.min(1, amount + (idle ? 1 : -1) * dt / .4));
    if (!amount) return;
    const blend = amount * amount * (3 - 2 * amount);
    for (const {upper, elbow, wrist, sign, handPose} of arms) {
      const t = sign * blend;
      wrist.getWorldQuaternion(handPose);
      function turn(bone: Object3D, angle: number) {
        bone.parent!.getWorldQuaternion(q);
        rotation.setFromAxisAngle(z, angle*t);
        bone.quaternion.premultiply(rotation.premultiply(inverse.copy(q).invert()).multiply(q));
      }
      turn(upper, dalia ? -.043 : -.018);
      turn(elbow, dalia ? -.18 : -.113);
      handPose.premultiply(rotation.setFromAxisAngle(y, -t * (dalia ? .55 : .48)));
      handPose.premultiply(rotation.setFromAxisAngle(z, t * .04));
      wrist.quaternion.copy(wrist.parent!.getWorldQuaternion(q).invert().multiply(handPose));
    }
  };
}
