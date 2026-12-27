import {Object3D,Vector3} from "three";
import {createIdleVfx} from "./idleVfx";
import type {Avatar} from "./avatarRig";

// Animate the original flat joints before retargeting. Anchor particles to
// the actual avatar after retargeting so differing proportions don't detach them.
export function importedIdle(source:Object3D,avatar:Avatar){
  const fx=createIdleVfx(source,5);
  const sourceHand=source.getObjectByName("Bip001LHand")!;
  const sourceHead=source.getObjectByName("Bip001Head")!;

  const chest=avatar.bones.Spine2??avatar.bones.Spine1??avatar.bones.Spine;
  const home=chest?.position.clone();
  const point=new Vector3(),up=new Vector3();
  const {Head,LHand}=avatar.bones;
  const size=Head.getWorldPosition(point).y/sourceHead.position.y;
  fx.mesh.scale.setScalar(size);
  let time=0, amount=0;
  return {fx, sync(idle:boolean,delta:number){
    const dt=Math.min(delta,.08);
    time+=dt;
    amount=Math.min(1,Math.max(0,amount+(idle?1:-1)*dt/.45));
    // The rotation-only retargeter omits chest translation. Restore breathing
    // relative to the rest position, never cumulatively or by moving the feet.
    if(chest && home && chest.parent){
      chest.position.copy(home);
      if(amount){
        const lift=amount*(.0035*Math.sin(time*1.68)+fx.breath*size);
        chest.parent.updateWorldMatrix(true,false);
        const inv=chest.parent.matrixWorld;
        up.set(0,1,0).transformDirection(avatar.root.matrixWorld);
        point.setFromMatrixPosition(inv).addScaledVector(up,lift);
        chest.position.add(chest.parent.worldToLocal(point));
      }
    }
    if(!fx.mesh.visible)return;
    const hand=fx.lifting&&LHand;
    const joint=hand||Head;
    joint.getWorldPosition(point);
    avatar.root.worldToLocal(point);
    fx.mesh.position.copy(point).addScaledVector(hand?sourceHand.position:sourceHead.position,-size);
  }};
}
