import * as T from 'three'
import {GLTFLoader} from 'three/examples/jsm/loaders/GLTFLoader.js'
import fs from 'node:fs'
globalThis.self=globalThis
globalThis.createImageBitmap=async b=>({width:1,height:1})
let f=fs.readFileSync('public/models/cantarella-lena.glb')
let {scene,animations}=await new GLTFLoader().parseAsync(f.buffer.slice(f.byteOffset,f.byteOffset+f.length),'')

import {stripTypeScriptTypes} from 'node:module'
const root='./'
const ts=fs.readFileSync(root+'src/components/characterPlayer.ts','utf8').replace('from "three"', 'from "' + import.meta.resolve('three') + '"')
const {createPlayer,live}=await import('data:text/javascript;base64,'+Buffer.from(stripTypeScriptTypes(ts)).toString('base64'))
for (const name of ['idle','talking','thinking','reading','walking','smiling']) {
 const clip=animations.find(c=>c.name===name)
 if (!clip?.validate()) throw Error('Missing or invalid '+name)
}
import assert from 'node:assert/strict'
const src=fs.readFileSync('src/components/idleVfx.ts','utf8').replace('from "three"', 'from "' + import.meta.resolve('three') + '"')
const {createIdleVfx,effects}=await import('data:text/javascript;base64,'+Buffer.from(stripTypeScriptTypes(src)).toString('base64'))
const player=createPlayer(scene,animations)
const fx=createIdleVfx(scene)
const bone=k=>scene.getObjectByName('Bip001'+k)
const hand=bone('LHand'),tip=bone('LFinger12')
const face=scene.getObjectByName('Cantarella_Face')
const val=k=>face.morphTargetInfluences[face.morphTargetDictionary[k]]
const matrix=new T.Matrix4()
for(const name of effects){
 let peak=0,blink=0,smile=0,speed=0,contact=0,rotation=0
 let last,prev
 for(let i=0;i<480;i++){
  player.update('idle',1/60)
  const baseline=hand.position.clone(), neutral=val('E_Close')
  const arm=baseline.distanceTo(bone('LForearm').position)
  fx.update(true,name,1/60)
  if(!fx.mesh.visible) break
  assert.ok(fx.mesh.count<=24)
  assert.ok(Math.abs(hand.position.distanceTo(bone('LForearm').position)-arm)<1e-6)
  assert.ok(fx.mesh.instanceMatrix.array.every(Number.isFinite))
  peak=Math.max(peak,hand.position.y)
  blink=Math.max(blink,val('E_Close'))
  smile=Math.max(smile,val('M_Smile_L'))
  if(last) speed=Math.max(speed,last.distanceTo(hand.position))
  if(prev) rotation=Math.max(rotation,prev.angleTo(hand.quaternion))
  last=hand.position.clone();prev=hand.quaternion.clone()
  if(name==='Butterfly'){
   fx.mesh.getMatrixAt(0,matrix)
   if(tip.position.distanceTo(new T.Vector3().setFromMatrixPosition(matrix))<.035)contact++
  }
  fx.restore()
  assert.ok(hand.position.equals(baseline))
  assert.equal(val('E_Close'),neutral)
 }
 console.log(name,{peak,speed,rotation,contact})
 assert.ok(speed<.035 && rotation<.25)
 if(name==='Butterfly')assert.ok(contact>60 && smile>.45 && peak>1.19)
 if(name==='Dew')assert.ok(peak>1.17)
 if(name==='Aura')assert.ok(blink>.99)
}
fx.restore();fx.update(false,undefined,.04)
let frames=0
while(!fx.mesh.visible && frames<2800){fx.update(true,undefined,1/60);frames++}
assert.ok(frames>=1200 && frames<=2701)
fx.restore();fx.update(false,undefined,.04);assert.ok(!fx.mesh.visible)
for(let i=0;i<180;i++){
 fx.restore();player.update('idle',1/60);fx.update(true,'Butterfly',1/60)
}
const raised=hand.position.clone()
assert.ok(raised.y>1.2)
for(let i=0;i<24;i++){
 fx.restore();player.update('talking',1/60)
 const baseline=hand.position.clone()
 fx.update(false,undefined,1/60)
 assert.ok(!fx.mesh.visible)
 if(i===0)assert.ok(raised.distanceTo(hand.position)<.01)
 if(i>=16)assert.ok(hand.position.equals(baseline))
}
fx.dispose();player.dispose()
console.log('Idle timing and interruption passed')
