import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { GraphNode, GraphEdge } from "../../store";

export const nodeTypes = new Map([
  ["note",     {label:"Memory",color:"#b071ff"}],
  ["document", {label:"Knowledge",color:"#3995ff"}],
  ["lesson",   {label:"Lesson",color:"#ffcf35"}],
  ["task",     {label:"Task",color:"#ff733d"}],
  ["skill",    {label:"Skill",color:"#2be8a0"}],
  ["tool",     {label:"Tool",color:"#ff60ba"}],
  ["registry", {label:"Registry",color:"#e7efff"}],
]);
export const nodeStyle=(type:string)=>nodeTypes.get(type)??{label:"Other",color:"#94a3b8"};
export const statusColors:Record<string,string>={
  verified:"#38f5ce",assumed:"#549cff",outdated:"#ffc35e",flagged:"#ff5269"
};
function makeGlowTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d") as CanvasRenderingContext2D;
  const r = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  r.addColorStop(0, "rgba(255,255,255,1)");
  r.addColorStop(0.16, "rgba(255,255,255,0.85)");
  r.addColorStop(0.4, "rgba(255,255,255,0.2)");
  r.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = r;
  g.fillRect(0, 0, 128, 128);
  return new THREE.CanvasTexture(c);
}

function sky(scene: THREE.Scene, glow: THREE.Texture) {
  ([
          [-900, 300, -1400, 0x6d28d9, 2600, 0.1],
          [1100, -400, -1200, 0xbe185d, 2200, 0.07],
          [200, 700, 1300, 0x4c1d95, 2800, 0.09],
        ] as number[][]).forEach((c) => {
          const s = new THREE.Sprite(
            new THREE.SpriteMaterial({
              map: glow, color: c[3], transparent: true, opacity: c[5],
              depthWrite: false, blending: THREE.AdditiveBlending,
            })
          );
          s.position.set(c[0], c[1], c[2]);
          s.scale.set(c[4], c[4], 1);
          scene.add(s);
        });
}

// Seed on a Fibonacci sphere, then relax charge, springs and centering.
function layout(nodes: GraphNode[], edges: GraphEdge[]) {
  const radius = Math.max(34, Math.cbrt(nodes.length)*24);
  const points = nodes.map((data,i) => {
    const y = 1-(2*i+1)/nodes.length, r = Math.sqrt(1-y*y), a = i*2.39996;
    const p = new THREE.Vector3(Math.cos(a)*r,y,Math.sin(a)*r).multiplyScalar(radius);
    return {data,p,v:new THREE.Vector3(), degree:0};
  });
  const index = new Map(points.map(n=>[n.data.id,n]));
  const links = edges.flatMap(e=>{
    const a=index.get(e.source), b=index.get(e.target);
    if(!a || !b || a===b)return [];
    a.degree++; b.degree++;
    return [{a,b,ref:e.type==="keywords" || e.type==="shared"}];
  });
  const delta=new THREE.Vector3();
  for(let alpha=1;alpha>.08;alpha*=.97) {
    for(let i=0;i<points.length;i++){
      const a=points[i];
      a.v.addScaledVector(a.p,-.024*alpha);
      for(let j=0;j<i;j++){
        const b=points[j];
        delta.subVectors(a.p,b.p);
        const charge=45*alpha/Math.max(64,delta.lengthSq());
        a.v.addScaledVector(delta,charge);
        b.v.addScaledVector(delta,-charge);
      }
    }
    for(const {a,b,ref} of links){
      delta.subVectors(a.p,b.p);
      const k=.24*alpha*(1-(ref?70:26)/Math.max(1,delta.length()))/Math.max(a.degree,b.degree);
      a.v.addScaledVector(delta,-k);
      b.v.addScaledVector(delta,k);
    }
    for(const n of points)n.p.add(n.v.multiplyScalar(.63));
  }
  return {points,links,index};
}

export function mountGalaxy(host:HTMLDivElement, nodes:GraphNode[], edges:GraphEdge[],
  pick:(id:string)=>void, hover:(text:string)=>void, lightweight=false) {
  const {points,links,index}=layout(nodes,edges);
  const renderer=new THREE.WebGLRenderer({alpha:true,antialias:!lightweight});
  renderer.setPixelRatio(Math.min(lightweight?1:1.75,window.devicePixelRatio,
    Math.sqrt((lightweight?780000:2100000)/Math.max(1,host.clientWidth*host.clientHeight))));
  const canvas=renderer.domElement;
  host.appendChild(canvas);
  const scene=new THREE.Scene(), glow=makeGlowTexture();
  sky(scene,glow);
  const cam=new THREE.PerspectiveCamera(50,1,.1,9000);
  const ctl=new OrbitControls(cam,canvas);
  const reduce=matchMedia("(prefers-reduced-motion: reduce)");
  ctl.autoRotateSpeed=.35;
  ctl.dampingFactor=.08;
  ctl.minDistance=18;
  ctl.enablePan=false;
  // Fit a wide cloud in the central viewport while retaining depth.
  const spread=(axis:"x"|"y"|"z")=>Math.max(1,...points.map(n=>Math.abs(n.p[axis])));
  const x=spread("x"),y=spread("y"),z=spread("z");
  const extent=Math.max(55,x,y,z);
  for(const {p} of points){
    p.set(p.x/x,p.y/y,p.z/z);
    if(points.length===1)p.set(0,0,0);
    const r=Math.hypot(p.x,p.z);
    p.y*=.54*(1-.19*r);
    p.multiplyScalar(extent/Math.max(1,r));
  }
  // Faint background dust has no graph IDs, links or hit targets.
  const dust=new Float32Array(950*3);
  for(let i=0;i<dust.length;i+=3){
    const t=i*2.39996, r=extent*Math.sqrt(i/dust.length);
    dust[i]=1.65*r*Math.cos(t);
    dust[i+1]=.73*r*Math.sin(t);
    dust[i+2]=-extent*(.3+.6*Math.cos(i*1.3));
  }
  const field=new THREE.BufferGeometry();
  field.setAttribute("position",new THREE.BufferAttribute(dust,3));
  scene.add(new THREE.Points(field,new THREE.PointsMaterial({
    map:glow,color:0x957aff,size:extent*.034,opacity:.45,transparent:true,
    blending:THREE.AdditiveBlending,depthWrite:false
  })));
  function resize(){
    const w=Math.max(1,host.clientWidth),h=Math.max(1,host.clientHeight);
    cam.aspect=w/h;
    cam.updateProjectionMatrix();
    renderer.setSize(w,h);
  }
  resize();
  const observer=new ResizeObserver(()=>{
    const oldDistance=home();
    resize();
    if(!selected)cam.position.multiplyScalar(home()/oldDistance);
    ctl.maxDistance=home()*4;
    dirty=true;
  });
  observer.observe(host);
  const home=()=>extent*Math.max(1.86,2.57/cam.aspect);
  cam.position.z=home();
  ctl.maxDistance=home()*4;
  const sprites=points.map(n=>{
    const {color}=nodeStyle(n.data.type);
    const sprite=new THREE.Sprite(new THREE.SpriteMaterial({
      map:glow,color,transparent:true,
      depthWrite:false,opacity:1
    }));
    const halo=new THREE.Sprite(new THREE.SpriteMaterial({
      map:glow,color,transparent:true,
      depthWrite:false,blending:THREE.AdditiveBlending,opacity:.24
    }));
    halo.scale.set(2.15,2.15,1);
    sprite.add(halo);
    const core=new THREE.Sprite(new THREE.SpriteMaterial({map:glow,transparent:true,
      depthWrite:false,blending:THREE.AdditiveBlending,opacity:1}));
    core.scale.set(.25,.25,1);
    sprite.add(core);
    sprite.position.copy(n.p);
    sprite.userData.id=n.data.id;
    scene.add(sprite);
    return sprite;
  });
  function lines(color:number){
    const line=new THREE.LineSegments(new THREE.BufferGeometry(),
      new THREE.LineBasicMaterial({color,transparent:true,depthWrite:false}));
    scene.add(line);
    return line;
  }
  const base=lines(0xa274ff),refs=lines(0x54caff),lit=lines(0xc4b5fd);
  const sparks=new THREE.Points(new THREE.BufferGeometry(),new THREE.PointsMaterial({
    color:0xe9defd,size:1.8,map:glow,transparent:true,depthWrite:false,blending:THREE.AdditiveBlending
  }));
  sparks.frustumCulled=false;
  scene.add(sparks);
  let selected="",spin=true,drag=false,idle=0,frame=0,last=0,dirty=true,phase=0;
  let active:typeof links=[];
  let flight: {from:THREE.Vector3,to:THREE.Vector3,origin:THREE.Vector3,target:THREE.Vector3,time:number}|undefined;
  let recalled=new Set<string>();
  function select(id:string){
    const node=index.get(id);
    const changed=selected!==id;
    selected=id;
    active=node?links.filter(l=>l.a===node||l.b===node):[];
    const neighbors=new Set(active.flatMap(l=>[l.a,l.b]));
    sprites.forEach((sprite,i)=>{
      const n=points[i],near=neighbors.has(n);
      const size=extent*Math.min(1,Math.sqrt(125/points.length))*(.035+Math.min(.11,Math.sqrt(n.degree)*.021))*(n===node?2.4:near?1.6:1);
      const hit=recalled.has(n.data.id);
      sprite.material.color.set(hit?"#55ffcf":nodeStyle(n.data.type).color);
      sprite.scale.setScalar(size*(hit?1.85:1));
      sprite.children.forEach(child=>{
        if(child instanceof THREE.Sprite)child.visible=!node||n===node||near;
      });
      sprite.material.opacity=!node ? 1 : n===node||near?1:.1;
    });
    for(const line of [base,refs,lit]){
      const list=line===lit?active:links.filter(l=>l.ref===(line===refs)&&l.a!==node && l.b!==node);
      line.geometry.dispose();
      line.geometry=new THREE.BufferGeometry().setFromPoints(list.flatMap(l=>[l.a.p,l.b.p]));
      line.material.opacity=line===lit ? .96 : node ? .04 : line===refs ? .24 : .21;
    }
    sparks.geometry.dispose();
    sparks.geometry=new THREE.BufferGeometry();
    sparks.geometry.setAttribute("position",new THREE.BufferAttribute(new Float32Array(active.length*9),3));
    if(changed){
      const target=node?.p.clone()??new THREE.Vector3();
      const to=node?target.clone().add(cam.position.clone().sub(ctl.target).setLength(extent*.86)):new THREE.Vector3(0,0,home());
      flight={from:cam.position.clone(),to,origin:ctl.target.clone(),target,time:performance.now()};
      idle=performance.now()+4000;
    }
    dirty=true;
  }
  const ray=new THREE.Raycaster();
  function hit(e:PointerEvent){
    const box=canvas.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2(2*(e.clientX-box.left)/box.width-1,1-2*(e.clientY-box.top)/box.height),cam);
    return ray.intersectObjects(sprites,false)[0]?.object.userData.id??"";
  }
  let startX=0,startY=0;
  canvas.onpointerdown=e=>{startX=e.clientX;startY=e.clientY};
  canvas.onpointerup=e=>{
    if(e.button===0 && Math.hypot(e.clientX-startX,e.clientY-startY)<5)pick(hit(e));
  };
  canvas.onpointermove=e=>{
    const n=drag?undefined:index.get(hit(e));
    canvas.style.cursor=n?"pointer":drag?"grabbing":"grab";
    hover(n?nodeStyle(n.data.type).label+" / "+n.data.status+" / "+n.data.label:"");
  };
  canvas.onpointerleave=()=>hover("");
  ctl.addEventListener("start",()=>{drag=true;flight=undefined});
  ctl.addEventListener("end",()=>{drag=false;idle=performance.now()+4000});
  ctl.addEventListener("change",()=>{dirty=true});
  function draw(now:number){
    if(document.hidden)return;
    if(lightweight&&!drag&&!flight&&now-last<49){
      frame=requestAnimationFrame(draw);
      return;
    }
    const dt=Math.min(.05,(now-last)/1000);
    last=now;
    ctl.enableDamping=!reduce.matches;
    ctl.autoRotate=spin&&!drag&&!selected&&!reduce.matches&&!flight&&now>idle;
    if(flight){
      const t=reduce.matches?1:Math.max(0,Math.min(1,(now-flight.time)/1400)),u=t*t*(3-2*t);
      cam.position.lerpVectors(flight.from,flight.to,u);
      ctl.target.lerpVectors(flight.origin,flight.target,u);
      if(t>=1)flight=undefined;
      dirty=true;
    }
    ctl.update(dt);
    sparks.visible=!reduce.matches && !!active.length;
    if(sparks.visible){
      phase=(phase+dt*.42)%1;
      const pos=sparks.geometry.getAttribute("position");
      active.forEach(({a,b},i)=>{
        for(let j=0;j<3;j++){
          const t=(phase+j/3)%1;
          pos.setXYZ(i*3+j,a.p.x*(1-t)+b.p.x*t,a.p.y*(1-t)+b.p.y*t,a.p.z*(1-t)+b.p.z*t);
        }
      });
      pos.needsUpdate=true;
      dirty=true;
    }
    if(dirty){renderer.render(scene,cam);dirty=false}
    frame=requestAnimationFrame(draw);
  }
  function visibility(){
    cancelAnimationFrame(frame);
    if(!document.hidden)frame=requestAnimationFrame(draw);
  }
  document.addEventListener("visibilitychange",visibility);
  visibility();
  return {select,highlight:(ids:string[])=>{recalled=new Set(ids);select(selected)},setSpin:(value:boolean)=>{spin=value},dispose(){
    cancelAnimationFrame(frame);
    document.removeEventListener("visibilitychange",visibility);
    observer.disconnect();
    ctl.dispose();
    scene.traverse(o=>{
      if(o instanceof THREE.Sprite || o instanceof THREE.LineSegments || o instanceof THREE.Points){
        o.material.dispose();
        if(!(o instanceof THREE.Sprite))o.geometry.dispose();
      }
    });
    glow.dispose();
    renderer.dispose();
    canvas.remove();
  }};
}
