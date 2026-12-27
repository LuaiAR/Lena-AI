from pathlib import Path
import subprocess
import pytest

pytestmark = pytest.mark.skipif(
    not (Path(__file__).resolve().parents[2]/"frontend/public/models/cantarella-lena.glb").is_file(),
    reason="Optional private rig fixture is not distributed",
)


def test_avatar_library():
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    script = r"""
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {GLTFLoader}=require('three/examples/jsm/loaders/GLTFLoader.js');
const {clone}=require('three/examples/jsm/utils/SkeletonUtils.js');
const {prepare,retarget,loadAvatar}=require('./src/components/avatarRig');
const {speechEvent}=require('./src/components/speechMotion');
const {createPlayer,clips}=require('./src/components/characterPlayer');
global.self=global;
(async()=>{
  const bytes=fs.readFileSync("public/models/cantarella-lena.glb");
  const json=JSON.parse(bytes.toString("utf8",20,20+bytes.readUInt32LE(12)));
  delete json.images; delete json.textures; json.materials=json.materials.map(()=>({}));
  json.buffers[0].uri="data:application/octet-stream;base64,"+bytes.subarray(28+bytes.readUInt32LE(12)).toString("base64");
  global.ProgressEvent=class {};
  const {scene,animations}=await new GLTFLoader().parseAsync(JSON.stringify(json),"");
  const imported=await loadAvatar(new File([JSON.stringify(json)],"test.gltf"));
  assert.match(imported.report,/20\/20 body joints.*Lip sync/);
  const target=clone(scene);
  target.getObjectByName("Bip001LUpperArm").name="mixamorigLeftArm";
  target.getObjectByName("mixamorigLeftArm").rotation.z+=0.4;
  const a=prepare(target);
  assert.equal(Object.keys(a.bones).length,20);
  const pose=retarget(scene,a), player=createPlayer(scene,animations);
  for(const clip of clips){
    const start=a.bones.Head.quaternion.clone();
    for(let i=0;i<35;i++){player.update(clip,.03);pose();}
    assert(start.angleTo(a.bones.Head.quaternion)>1e-6,clip);
  }
  const {idleArms}=require('./src/components/avatarRig');
  for(let i=0;i<20;i++){player.update('idle',.05);pose();}
  // The two imported rigs use a parented chain. Cantarella has flat tracks.
  a.bones.LUpperArm.attach(a.bones.LForearm);
  a.bones.LForearm.attach(a.bones.LHand);
  pose();
  const position=()=>a.bones.LHand.getWorldPosition(a.bones.LHand.position.clone());
  const baseline=position();
  for(const name of ['Dalia.glb','Foxy.glb','Ruby.glb']){
    const relax=idleArms(a,name);
    pose();relax(true,.4);
    const relaxed=position();
    if(name==='Ruby.glb')assert(relaxed.distanceTo(baseline)<1e-6);
    else assert(relaxed.x<baseline.x-.005);
    pose();relax(true,.05);
    assert(position().distanceTo(relaxed)<1e-6);
    pose();relax(false,.4);
    assert(position().distanceTo(baseline)<1e-6);
  }
  // Rest transforms from the Blender rig supersede the legacy filename rule.
  const rig=new (require('three').Group)();
  rig.name='Avatar';
  a.root.add(rig);
  for(const side of ['L','R']){
    for(const key of ['Gesture','UpperArmRest','ForearmRest','HandRest'])
      rig.userData[side+key]=[0,0,0,1];
  }
  const native=idleArms(a,'Foxy.glb');
  pose();
  const gesture=a.bones.LHand.quaternion.clone();
  native(true,.4);
  assert(Math.abs(a.bones.LHand.quaternion.w-1)<1e-6);
  pose();native(false,.4);
  assert(a.bones.LHand.quaternion.equals(gesture));
  const face=target.getObjectByName("Cantarella_Face");
  speechEvent({type:"speech_motion",id:"a",startMs:100,fps:20,frames:[[255,0,0,0]]});
  a.face(100,true);
  assert.equal(face.morphTargetInfluences[face.morphTargetDictionary.Aa],1);
  a.face(200,true);
  assert.equal(face.morphTargetInfluences[face.morphTargetDictionary.Aa],0);
  await assert.rejects(loadAvatar(new File(["bad"],"bad.glb")));
  assert.throws(()=>prepare(new (require("three").Group)()),/humanoid/);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    runner = """const es=require('esbuild');
const result=es.buildSync({stdin:{contents:require('fs').readFileSync(0,'utf8'),resolveDir:process.cwd()},
bundle:true,platform:'node',write:false});
eval(result.outputFiles[0].text);"""
    subprocess.run(["node", "-e", runner], input=script, cwd=frontend,
                   encoding="utf-8", errors="replace", check=True, timeout=60)
