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
const values=()=>['Aa','E','O','U'].map(k=>mesh.morphTargetInfluences[mesh.morphTargetDictionary[k]])
const event=process.argv[2]?JSON.parse(fs.readFileSync(process.argv[2],'utf8'))[0]:
  {type:'speech_motion',id:'one',startMs:500,fps:50,frames:[[0,0,0,0],[255,0,0,0],[0,255,0,0],[0,0,255,0],[0,0,0,255],[0,0,0,0]]}
speechEvent(event)
mouth(event.startMs-100)

speechEvent({type:'speech_end',id:'stale'})
let peak=0
for(let i=0;i<event.frames.length;i++){
 const time=event.startMs+i*1000/event.fps
 mouth.restore()
 player.update('talking',.02)
 mouth(time)
 values().forEach((v,j)=>assert.ok(Math.abs(v-event.frames[i][j]/255*(j===3?.32:1))<1e-5))
 peak=Math.max(peak,...values())
}
assert.ok(peak>0)
assert.deepEqual(weightsAt(event.startMs+1e6),[0,0,0,0])
speechEvent({type:'speech_end',id:event.id})
mouth(event.startMs+20)
assert.deepEqual(values(),[0,0,0,0])
console.log('Passed',event.frames.length,'speech frames')
speechEvent({...event,id:"next",frames:[[255,0,0,0]]})
speechEvent({type:"speech_end",id:event.id})
assert.equal(weightsAt(event.startMs)[0],1)
speechEvent({type:"speech_end",id:"next"})
assert.equal(weightsAt(event.startMs)[0],0)
player.dispose()
