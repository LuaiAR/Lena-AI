import {Mesh, Object3D, Vector3, Quaternion, DynamicDrawUsage} from "three";

// Two damped sections per lock. The root stays pinned, the ends trail the
// middle section. Displacements are added in bind space before skinning.
export function createHairMotion(root:Object3D, head:Object3D) {
  const locks:Array<{update:(x:number,z:number,tx:number,tz:number)=>void,restore:()=>void}>=[];
  root.traverse(node=>{
    if(!(node instanceof Mesh))return;
    const tag=node.name+" "+[node.material].flat().map(m=>m.name).join(" ");
    if(!/hair|bangs|ponytail/i.test(tag)||/brow|lash|hairband|hairclip|hairpin/i.test(tag))return;
    const original=node.geometry, geometry=original.clone();
    const pos=geometry.getAttribute("position"),base=original.getAttribute("position");
    if(!pos?.count){geometry.dispose();return}
    node.geometry=geometry;
    if("setUsage" in pos)pos.setUsage(DynamicDrawUsage);
    geometry.computeBoundingBox();
    const box=geometry.boundingBox!,span=box.max.y-box.min.y;
    const weights=new Float32Array(pos.count);
    const bangs=/bangs/i.test(tag);
    const scale=Math.min(span*.115,bangs?.008:.062);
    for(let i=0;i<pos.count;i++){
      const v=Math.min(1,Math.max(0,((box.max.y-base.getY(i))/Math.max(.001,span)-.23)/.77));
      weights[i]=v*v*(2-v);
    }
    locks.push({
      update(x,z,tx,tz){
        for(let i=0;i<pos.count;i++){
          const w=weights[i];if(!w)continue;
          const dx=scale*w*(x+(tx-x)*w),dz=scale*w*(z+(tz-z)*w);
          pos.setXYZ(i,base.getX(i)+dx,base.getY(i)+(dx*dx+dz*dz)/Math.max(.01,span*2),base.getZ(i)+dz);
        }
        pos.needsUpdate=true;
      },
      restore(){node.geometry=original;geometry.dispose()}
    });
  });
  const previous=new Vector3(),point=new Vector3(),motion=new Vector3(),inverse=new Quaternion();
  const middle=new Vector3(),tip=new Vector3(),mv=new Vector3(),tv=new Vector3(),force=new Vector3();
  let time=0,ready=false;
  function spring(p:Vector3,v:Vector3,goal:Vector3,k:number,damping:number,h:number){
    v.addScaledVector(force.subVectors(goal,p),k*h).multiplyScalar(Math.exp(-damping*h));
    p.addScaledVector(v,h).clampLength(0,1);
  }
  return {count:locks.length,dispose(){locks.forEach(l=>l.restore())},update(delta:number,walking:boolean){
    if(!locks.length||!head)return;
    const dt=Math.min(delta,.066);if(dt<=0)return;
    head.updateWorldMatrix(true,false);
    // Track a point just behind the head so rotation also creates inertia.
    point.set(0,.05,-.14).applyQuaternion(head.getWorldQuaternion(inverse)).add(head.getWorldPosition(motion));
    if(!ready||delta>.25){previous.copy(point);ready=true}
    motion.subVectors(previous,point).multiplyScalar(2.2/dt).applyQuaternion(root.getWorldQuaternion(inverse).invert());
    previous.copy(point);
    time+=dt;
    motion.y=0;
    motion.x+=.066*Math.sin(time*2.1)+.041*Math.sin(time*3.6);
    motion.z+=walking?-.42:.046*Math.sin(time*1.72);
    motion.clampLength(0,.88);
    const steps=Math.ceil(dt*120),h=dt/steps;
    for(let i=0;i<steps;i++){
      spring(middle,mv,motion,165,17,h);
      spring(tip,tv,middle,88,10,h);
    }
    locks.forEach(l=>l.update(middle.x,middle.z,tip.x,tip.z));
  }};
}
