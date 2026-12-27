import {Object3D, Quaternion, Vector3} from "three";

// Keep the recorded hands, wrists and fingers together. One small accent
// per line, with space for the original performance on longer replies.
export const gestures = [
  {name:"Open hands", left:.075, right:.075, nod:.018},
  {name:"Present", left:0, right:.115, nod:0},
  {name:"Hand to heart", left:-.065, right:0, nod:.04},
  {name:"Emphasize", left:.06, right:0, nod:.063},
  {name:"Compare", left:.085, right:-.035, nod:.02},
];

export function createGestures(root:Object3D) {
  const head=root.getObjectByName("Bip001Head")!;
  const savedHead=new Quaternion(), z=new Vector3(0,0,1);
  const arms=["L","R"].map(side=>{
    const get=(name:string)=>root.getObjectByName("Bip001"+side+name)!;
    const shoulder=get("UpperArm"), hand=get("Hand");
    const digits=Array.from({length:5},(_,i)=>["","1","2"].map(j=>get("Finger"+i+j))).flat();
    const parts=[shoulder,get("Forearm"),hand,...digits.filter(Boolean)];
    const saved=parts.map(o=>({p:o.position.clone(),q:o.quaternion.clone()}));
    const turn=new Quaternion(), x=new Vector3(1,0,0);
    let lower=0;
    return {
      reset(){lower=0},
      restore(){parts.forEach((o,i)=>{o.position.copy(saved[i].p);o.quaternion.copy(saved[i].q)})},
      apply(angle:number,amount:number,dt:number){
        // Attenuate near the face. Never move the hand across the mouth.
        const clearance=Math.max(0,Math.min(1,(head.position.y-hand.position.y-.10)/.15));
        const near=Math.max(0,Math.min(1,(.26-Math.abs(head.position.x-hand.position.x))/.16));
        const high=Math.max(0,Math.min(1,(hand.position.y-head.position.y+.265)/.135));
        const goal=.76*near*high;
        lower=amount ? lower+(goal-lower)*(1-Math.exp(-dt*9)) : 0;
        turn.setFromAxisAngle(z,angle*clearance);
        parts.forEach((o,i)=>{
          saved[i].p.copy(o.position);saved[i].q.copy(o.quaternion);
          if(i)o.position.sub(shoulder.position).applyQuaternion(turn).add(shoulder.position);
          o.quaternion.premultiply(turn);
        });
        // Rotate the hand and all digits as a unit around the elbow.
        const elbow=parts[1].position;
        turn.setFromAxisAngle(x,lower*amount);
        for(let i=1;i<parts.length;i++){
          const p=parts[i];
          if(i>1)p.position.sub(elbow).applyQuaternion(turn).add(elbow);
          p.quaternion.premultiply(turn);
        }
      }
    };
  });
  let time=0, index=-1, applied=false, speaking=false, release=0;
  return {
    restore(){
      if(!applied)return;
      head.quaternion.copy(savedHead);
      arms.forEach(a=>a.restore());
      applied=false;
    },
    update(talking:boolean,dt:number){
      if(talking&&!speaking&&release===0){index=(index+1)%gestures.length;time=0}
      speaking=talking;
      release=Math.min(1,Math.max(0,release+(talking?1:-1)*dt/.32));
      if(!release){arms.forEach(a=>a.reset());return;}
      time+=dt;
      if(time>=9.5){time-=9.5;index=(index+1)%gestures.length}

      const strength=(time<=.65||time>=2.85)?0:Math.sin((time-.65)*Math.PI/2.2)**2*release;
      const g=gestures[index];
      savedHead.copy(head.quaternion);
      head.rotateX(g.nod*strength);
      arms[0].apply(g.left*strength,release,dt);
      arms[1].apply(-g.right*strength,release,dt);
      applied=true;
    }
  };
}
