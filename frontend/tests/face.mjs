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
const player=createPlayer(scene,animations)
import assert from 'node:assert/strict'
const motionSource=fs.readFileSync(root+'src/components/speechMotion.ts','utf8').replace('from "three"', 'from "' + import.meta.resolve('three') + '"')
const {createMouth,speechEvent,weightsAt}=await import('data:text/javascript;base64,'+Buffer.from(stripTypeScriptTypes(motionSource)).toString('base64'))
const mouth=createMouth(scene,animations.find(c=>c.name==='talking'))

const mesh=scene.getObjectByName('Cantarella_Face')
const keys=['Aa','E','O','U','A','I','M_OpenSmall','M_Nutcracker']
const weight=k=>mesh.morphTargetInfluences[mesh.morphTargetDictionary[k]]
assert.equal(Object.keys(mesh.morphTargetDictionary).length,36)
for(const name of ["idle","talking"]) {
 const clip=animations.find(c=>c.name===name)
 const track=clip.tracks.find(t=>t.name==='Cantarella_Face.morphTargetInfluences')
 assert.equal(track.getValueSize(),36)
 for(let i=0;i<track.values.length;i+=36) {
   assert.equal(track.values[i+4],0)
   assert.equal(track.values[i+5],0)
 }
}
const frames=keys.map((_,i)=>keys.map((_,j)=>i===j?180:0))
speechEvent({type:"speech_motion",startMs:0,fps:50,id:"eight",frames})
for(let i=0;i<8;i++){
 mouth.restore()
 player.update('talking',.02)
 mouth(i*20)
 keys.forEach((k,j)=>assert.ok(Math.abs(weight(k)-frames[i][j]/255)<1e-6))
}
mouth(10)
assert.equal(weight('Aa'),90/255)
assert.equal(weight('E'),90/255)
speechEvent({type:"speech_end",id:"eight"})
mouth(20)
keys.forEach(k=>assert.equal(weight(k),0))
player.dispose()
console.log("Native controls, neutral smile, interpolation and speech end passed")

// Split lip edges must follow their matching inner-lip vertices.
const geo=mesh.geometry, base=geo.attributes.position
for(const key of ['Aa','O','A','I','E','U']){
 const delta=geo.morphAttributes.position[mesh.morphTargetDictionary[key]]
 const split=new Map()
 let matches=0
 for(let i=0;i<base.count;i++){
   const x=base.getX(i), y=base.getY(i), z=base.getZ(i)
   if(Math.abs(x)>.015 || y<1.4 || y>1.412 || z<.028)continue
   const k=[x,y,z].join(',')
   const moved=Math.hypot(delta.getX(i),delta.getY(i),delta.getZ(i))>1e-7
   if(split.has(k)){assert.equal(moved,split.get(k),key+' pinned lip edge');matches++}
   split.set(k,moved)
 }
 assert.ok(matches>10)
}
console.log('Lip seam movement passed')
