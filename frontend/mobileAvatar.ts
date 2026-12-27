import * as THREE from "three";
import {GLTFLoader} from "three/examples/jsm/loaders/GLTFLoader.js";
import {createPlayer} from "./src/components/characterPlayer";

const renderer = new THREE.WebGLRenderer({alpha:true,antialias:true});
document.body.appendChild(renderer.domElement);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(32,1,.05,10);
const light = new THREE.DirectionalLight(0xfff2eb,1.7);
light.position.set(1,2,3);
scene.add(light,new THREE.HemisphereLight(0xfffaff,0xc1aeff,2));
function resize(){
  camera.aspect=innerWidth/innerHeight;
  camera.updateProjectionMatrix();
  renderer.setPixelRatio(Math.min(devicePixelRatio,1.6));
  renderer.setSize(innerWidth,innerHeight);
}
resize();
addEventListener("resize",resize);
let energy=0, talking=false, thinking=false;
Object.assign(window,{voice:(e:number,t:boolean,b:boolean)=>{energy=e;talking=t;thinking=b}});
new GLTFLoader().load("lena.glb",({scene:model,animations})=>{
  scene.add(model);
  const player=createPlayer(model,animations);
  const face=model.getObjectByName("Cantarella_Face") as THREE.Mesh;
  const mouth=face?.morphTargetDictionary?.Aa;
  const focus=new THREE.Vector3(0,1.48,0);
  if(face){
    face.geometry.computeBoundingBox();
    face.localToWorld(face.geometry.boundingBox!.getCenter(focus));
  }
  camera.position.set(0,focus.y-.09,1.31);
  let last=0;
  function render(now:number){
    requestAnimationFrame(render);
    if(now-last<39)return;
    player.update(talking?"talking":thinking?"thinking":"idle",Math.min(.08,(now-last)/1000));
    last=now;
    if(mouth!==undefined && face.morphTargetInfluences)
      face.morphTargetInfluences[mouth]=talking?energy*.86:0;
    renderer.render(scene,camera);
    if(document.title!=="ready")document.title="ready";
  }
  requestAnimationFrame(render);
});
