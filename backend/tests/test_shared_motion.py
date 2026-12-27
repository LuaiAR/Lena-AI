from pathlib import Path
import subprocess
import pytest

pytestmark = pytest.mark.skipif(
    not (Path(__file__).resolve().parents[2]/"frontend/public/models/cantarella-lena.glb").is_file(),
    reason="Optional private rig fixture is not distributed",
)


def test_shared_avatar_motion():
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    script = r"""
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {GLTFLoader}=require('three/examples/jsm/loaders/GLTFLoader.js');
const {createPlayer,clips}=require('./src/components/characterPlayer');
global.self=global;
(async()=>{
  const bytes=fs.readFileSync("public/models/cantarella-lena.glb");
  const json=JSON.parse(bytes.toString("utf8",20,20+bytes.readUInt32LE(12)));
  delete json.images; delete json.textures; json.materials=json.materials.map(()=>({}));
  json.buffers[0].uri="data:application/octet-stream;base64,"+bytes.subarray(28+bytes.readUInt32LE(12)).toString("base64");
  global.ProgressEvent=class {};
  const {scene,animations}=await new GLTFLoader().parseAsync(JSON.stringify(json),"");
  const {createHairMotion}=require('./src/components/hairMotion');
  const {createGestures,gestures}=require('./src/components/talkGestures');
  const player=createPlayer(scene,animations),speech=createGestures(scene);
  const head=scene.getObjectByName("Bip001Head"),lock=scene.getObjectByName("Cantarella_Hair");
  const shared=lock.geometry,hair=createHairMotion(scene,head);
  assert.equal(hair.count,2);
  assert.notEqual(shared,lock.geometry);
  const base=shared.attributes.position;
  let tip=0,root=0;
  for(let i=0;i<base.count;i++){
    if(base.getY(i)<base.getY(tip))tip=i;
    if(base.getY(i)>base.getY(root))root=i;
  }
  const hands=['L','R'].map(s=>scene.getObjectByName('Bip001'+s+'Hand'));
  let last,peak=0,sway=0;
  let deviation=0;
  for(let frame=0;frame<1050;frame++){
    speech.restore();
    const talking=frame>=30&&frame<1005;
    player.update(talking?'talking':'idle',1/60);
    const recorded=hands.map(h=>h.position.clone());
    const elbows=['L','R'].map(s=>scene.getObjectByName('Bip001'+s+'Forearm'));
    const lengths=recorded.map((p,i)=>p.distanceTo(elbows[i].position));
    speech.update(talking,1/60);
    const now=hands.map(h=>h.position.clone());
    if(frame===130)assert(now[0].y<recorded[0].y-.045,'hand should clear lower face');
    now.forEach((p,i)=>assert(Math.abs(p.distanceTo(elbows[i].position)-lengths[i])<1e-6));
    if(last)now.forEach((p,i)=>peak=Math.max(peak,p.distanceTo(last[i])));
    last=now;
    now.forEach((p,i)=>deviation=Math.max(deviation,p.distanceTo(recorded[i])));
    if(frame%5===0){
      hair.update(1/12,false);
      const p=lock.geometry.attributes.position;
      sway=Math.max(sway,Math.abs(base.getX(tip)-p.getX(tip)));
      assert.equal(base.getX(root),p.getX(root));
    }
    speech.restore();
    hands.forEach((h,i)=>assert(h.position.equals(recorded[i])));
  }
  assert.equal(gestures.length,5);
  assert(deviation>0 && deviation<.19,"gesture moved too far from recorded pose "+deviation);
  assert(peak<.1,'hand step '+peak);
  assert(sway>.0001&&sway<.07);
  hair.dispose();assert.equal(lock.geometry,shared);
  player.dispose();
  const {prepare,retarget}=require('./src/components/avatarRig');
  const {clone}=require('three/examples/jsm/utils/SkeletonUtils.js');
  const {importedIdle}=require('./src/components/importedIdle');
  const {effects}=require('./src/components/idleVfx');
  const avatar=prepare(clone(scene));
  const layer=importedIdle(scene,avatar),pose=retarget(scene,avatar);
  const fx=layer.fx;
  avatar.root.add(fx.mesh);
  function frame(active){
    fx.restore();player.update(active?'idle':'talking',1/60);
    fx.update(active,undefined,1/60);pose();layer.sync(active,1/60);
  }
  for(let i=0;i<305;i++)frame(true);
  assert(fx.mesh.visible,'automatic idle did not start');
  for(const effect of effects){
    fx.play(effect);
    for(let i=0;i<170;i++)frame(true);
    assert(fx.mesh.visible && fx.mesh.count>0,effect);
    assert.equal(fx.lifting,['Butterfly','Dew'].includes(effect));
    assert(Number.isFinite(fx.mesh.position.length()));
    frame(false);
    assert(!fx.mesh.visible);
    for(let i=0;i<28;i++)frame(false);
  }
  fx.dispose();player.dispose();
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    runner = """const es=require('esbuild');
const result=es.buildSync({stdin:{contents:require('fs').readFileSync(0,'utf8'),resolveDir:process.cwd()},
bundle:true,platform:'node',write:false});
eval(result.outputFiles[0].text);"""
    subprocess.run(["node", "-e", runner], input=script, cwd=frontend,
                   encoding="utf-8", errors="replace", check=True, timeout=60)
