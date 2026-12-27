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
const jaw=scene.getObjectByName('jawbonex'), lip=scene.getObjectByName('c_lips_botx')
const faceSource=fs.readFileSync(root+'src/components/expression.ts','utf8').replace('from "three"', 'from "' + import.meta.resolve('three') + '"')
const {createExpression,classify,reactToReply,reaction,clearReaction,faces}=await import('data:text/javascript;base64,'+Buffer.from(stripTypeScriptTypes(faceSource)).toString('base64'))
for (const [line,label] of [
  ["Excellent work!", "warm"], ["That's interesting.", "curious"], ["What do you think?", "curious"],
  ["Wow, that was unexpected!", "surprised"], ["I’m sorry, I couldn’t save it.", "concerned"],
  ["No errors found.", "warm"], ["Checking the files.", "focused"], ["It is Tuesday.", "neutral"]
]) assert.equal(classify(line),label)
reactToReply("Wow!",true,100)
assert.equal(reaction("speaking",240)[0],"surprised")
assert.equal(reaction("idle",2000)[0],"neutral")
reactToReply("Sorry!",false,100)
assert.equal(reaction("idle",300)[0],"concerned")
clearReaction()
assert.equal(reaction("idle")[0],"neutral")
const face=createExpression(scene)

const mesh=scene.getObjectByName('Cantarella_Face')
const value = k => mesh.morphTargetInfluences[mesh.morphTargetDictionary[k]]
function points(m){
 scene.updateMatrixWorld(true)
 const out=[]
 for(let j=0;j<m.geometry.attributes.position.count;j++)out.push(m.getVertexPosition(j,new T.Vector3()))
 return out
}
player.update('idle',0)
for(const mood of faces){
 face.restore()
 const neutral=points(mesh)
 const base=mesh.morphTargetInfluences.slice()
 for(let i=0;i<100;i++)face.apply(mood,1,1/60,false)
 const moved=points(mesh)
 const delta=Math.max(...moved.map((p,i)=>p.distanceTo(neutral[i])))
 assert.ok(delta>.00015 && delta<.009,mood+' '+delta)
 console.log(mood,'face movement in mm', (delta*1000).toFixed(2))
 face.restore()
 assert.deepEqual(mesh.morphTargetInfluences,base)
}
const packet={type:'speech_motion',id:'motion',fps:50,startMs:0,frames:[[255,0,0,0]]}
speechEvent(packet)
let blinks=0
for(let i=0;i<1800;i++){
 face.restore()
 mouth.restore()
 player.update('talking',1/60)
 mouth(0)

 const blink=value('E_Close')
 face.apply(faces[Math.floor(i/90)%faces.length],1,1/60,true)
 assert.equal(value('Aa'),1)
 assert.equal(value('E_Close'),blink)
 if(blink>.8)blinks++
}
assert.ok(blinks>0)
console.log('Passed 1800 speech frames and',blinks,'closed-lid frames')
face.restore()
player.dispose()
