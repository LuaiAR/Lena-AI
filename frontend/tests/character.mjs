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
player.dispose()
const hand=scene.getObjectByName('Bip001LHand'),book=scene.children.find(n=>n.name.includes('Reading'))
let last=new T.Vector3(),max=0
for (const [state,count] of [['idle',60],['listening',4],['thinking',9],['speaking',1200],['working',200],['walking',190],['thinking',75],['idle',60]]) {
 for(let j=0;j<count;j++){
 player.update(live[state]??state,1/60);scene.updateMatrixWorld(true)
 if(!Number.isFinite(hand.position.x))throw Error('NaN')
 if(j>0)max=Math.max(max,last.distanceTo(hand.position))
 last.copy(hand.position)
 if(j>32 && Math.abs(book.scale.x-(state==='working'?.855*.84:0))>.001)throw Error('book')
 }
 console.log(state,hand.position.toArray().map(x=>x.toFixed(3)),book.scale.x)
}
if(max<0.001 || max>0.15)throw Error('Unexpected hand movement '+max)
console.log('max hand delta',max)
player.dispose()