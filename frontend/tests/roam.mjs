import assert from 'node:assert/strict'
import fs from 'node:fs'
import {stripTypeScriptTypes} from 'node:module'
const load = text => import('data:text/javascript;base64,'+Buffer.from(stripTypeScriptTypes(text)).toString('base64'))
const logic=fs.readFileSync('src/roam.ts','utf8')
const {planWalk,pointAt}=await load(logic)
let cases=0
for (const [left,top,width,height] of [[0,0,1920,1040],[-2560,-300,2560,1392],[1920,64,3840,2096],[100,-960,1280,960]]) {
 const area={position:{x:left,y:top},size:{width,height}}
 for (const scale of [1,1.25,1.5,2]) {
  const size={width:480*scale,height:720*scale}
  for(const offset of [-20,width/3,width-100]){
   const plan=planWalk(area,size,{x:left+offset,y:top+height-50})
   if(size.height>height){assert.equal(plan,null);continue}
   let last=pointAt(plan,0)
   for(let i=0;i<410;i++){
    const p=pointAt(plan,i/60)
    assert.ok(p.x>=left && p.x+size.width<=left+width)
    assert.ok(p.y>=top && p.y+size.height<=top+height)
    assert.ok(plan.direction*(p.x-last.x)>=0)
    last=p
   }
   assert.ok(last.done)
   assert.equal(planWalk(area,size,last).direction,-plan.direction)
   cases++
  }
 }
}
console.log(cases,'monitor, direction and DPI cases passed')
const hook=fs.readFileSync('src/useDesktopWalk.ts','utf8').split('export function useDesktopWalk')[1]
const states=[true,0,''],effects=[],timers=new Map(),positions=[]
let index=0,id=0
const desktop={
 outerPosition:async()=>({x:400,y:100}), outerSize:async()=>({width:480,height:720}),
 isMinimized:async()=>false,isMaximized:async()=>false,
 setPosition:async p=>positions.push(p)
}
globalThis.mockWalk={
 useState:()=>{const i=index++;return [states[i],val=>states[i]=val]},
 useEffect:fn=>effects.push(fn),
 getCurrentWindow:()=>desktop,
 currentMonitor:async()=>({workArea:{position:{x:0,y:0},size:{width:1920,height:1040}}}),
 PhysicalPosition:class {constructor(x,y){this.x=x;this.y=y}},
 window:{setTimeout:fn=>{timers.set(++id,fn);return id},clearTimeout:key=>timers.delete(key)},
 document:{hidden:false}
}
const {useDesktopWalk}=await load(logic+'\nconst {useState,useEffect,getCurrentWindow,currentMonitor,PhysicalPosition,window,document}=globalThis.mockWalk;\nexport function useDesktopWalk'+hook)
const tick=async()=>{const [key,fn]=timers.entries().next().value;timers.delete(key);fn();await new Promise(resolve=>setImmediate(resolve))}
useDesktopWalk(true)
const cancel=effects[0]()
await tick(); await tick()
assert.equal(positions.length,1)
cancel()
assert.equal(timers.size,0)
index=0;effects.length=0
useDesktopWalk(false)
effects[0]()
assert.equal(timers.size,0)
assert.equal(states[1],0)
console.log('Mock Tauri start, cancellation and conversation pause passed')
