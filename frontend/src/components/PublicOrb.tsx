import {useRef} from "react";
import {useFrame} from "@react-three/fiber";
import type { Group } from "three";

export function PublicOrb({animate,speaking}:{animate:boolean;speaking:boolean}){
  const orb=useRef<Group>(null);
  useFrame(({clock},dt)=>{
    const group=orb.current;
    if(!group)return;
    const t=clock.elapsedTime;
    if(animate)group.rotation.y+=Math.min(.05,dt)*.28;
    group.position.y=.9+(animate ? .044*Math.sin(t*1.6):0);
    group.scale.setScalar(1+(speaking ? .06*Math.sin(t*15):0));
  });
  return <group ref={orb} position={[0,.9,0]}>
    <mesh><icosahedronGeometry args={[.355,3]}/>
      <meshStandardMaterial color="#263897" emissive={speaking?"#2184ac":"#22145e"} metalness={.48} roughness={.26}/></mesh>
    <mesh><icosahedronGeometry args={[.387,2]}/>
      <meshBasicMaterial color="#84efff" wireframe transparent opacity={.44}/></mesh>
    {["#62f6ed","#b59cff","#488eff"].map((color,i)=>
      <mesh key={color} rotation={[.45+i*.76,i*.85,.18]}>
        <torusGeometry args={[.46+i*.052,.008,10,120]}/><meshBasicMaterial color={color}/>
      </mesh>)}
  </group>;
}
