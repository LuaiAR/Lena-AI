import {useLayoutEffect, useRef} from "react";
import {createHairMotion} from "./hairMotion";
import {createGestures} from "./talkGestures";
import { createIdleVfx, type Effect } from "./idleVfx";
import { createExpression, reaction } from "./expression";
import type { CharacterState } from "../store";
import { createMouth } from "./speechMotion";
import { useEffect, useMemo } from "react";
import { useGLTF } from "@react-three/drei";
import { useFrame } from "@react-three/fiber";
import { clone } from "three/examples/jsm/utils/SkeletonUtils.js";
import { Mesh, MeshToonMaterial, DataTexture, LinearFilter, RedFormat } from "three";
import { createPlayer, type Clip } from "./characterPlayer";

// One small diffuse ramp keeps the face softly banded under the existing lights.
const tones = new Uint8Array([22,22,24,25,28,32,38,52,84,130,149,155,197,209,217,222]);
const gradient = new DataTexture(tones, tones.length, 1, RedFormat);
gradient.minFilter = gradient.magFilter = LinearFilter;
gradient.needsUpdate = true;

interface Props {
  vfx: boolean;
  clip: Clip;
  direction: number;
  state: CharacterState;
}
export function Character({ clip, state, direction, vfx }: Props) {
  const liveSpeech = state === "speaking";
  // Embedded images already have their intended per-material resolutions.
  const { scene, animations } = useGLTF("/models/cantarella-lena.glb", false, false);
  const model = useMemo(() => {
    const copy = clone(scene);
    copy.scale.setScalar(1.09);
    copy.traverse(node => {
      if (node instanceof Mesh) {
        node.frustumCulled = false;
        node.castShadow = true;
        if (node.material.name === "Face") {
          const { map, side, color } = node.material;
          node.material = new MeshToonMaterial({ name: "Face", map, side, color, gradientMap: gradient });
        }
      }
    });
    return copy;
  }, [scene]);
  useEffect(() => () => {
    model.traverse(node => {
      if (node instanceof Mesh && node.material instanceof MeshToonMaterial) node.material.dispose();
    });
  }, [model]);
  const player = useMemo(() => createPlayer(model, animations), [model, animations]);
  const gestures=useMemo(()=>createGestures(model),[model]);
  const face = useMemo(() => createExpression(model), [model]);
  useEffect(() => () => { face.restore(); player.dispose(); }, [face, player]);
  const mouth = useMemo(() => createMouth(model, animations.find(c => c.name === "talking")!), [model, animations]);
  const idle = useMemo(() => createIdleVfx(model,5), [model]);
  useEffect(() => {
    const play=(e:Event)=>idle.play((e as CustomEvent<Effect>).detail);
    window.addEventListener("play-idle",play);
    model.add(idle.mesh);
    return () => { window.removeEventListener("play-idle",play); idle.restore(); model.remove(idle.mesh); idle.dispose(); };
  }, [model, idle]);
  const hair = useRef<ReturnType<typeof createHairMotion>>();
  useLayoutEffect(()=>{
    const motion=createHairMotion(model,model.getObjectByName("Bip001Head")!);
    hair.current=motion;
    return ()=>{ motion.dispose(); hair.current=undefined; };
  },[model]);
  useFrame(({camera}, dt) => {
    const heading = direction ? Math.atan2(camera.position.x, camera.position.z) + direction * 1.37 : 0;
    const diff = heading - model.rotation.y;
    model.rotation.y += Math.atan2(Math.sin(diff), Math.cos(diff)) * (1-Math.exp(-dt*9));
    idle.restore();
    face.restore();
    mouth.restore();
    gestures.restore();
    player.update(clip, dt);
    gestures.update(clip==="talking",Math.min(dt,.08));
    if (liveSpeech) mouth(Date.now());
    const [mood, amount] = reaction(state);
    face.apply(mood, amount, dt, liveSpeech);
    idle.update(vfx && !document.hidden && state === "idle" && clip === "idle", undefined, dt);
    hair.current?.update(dt,clip==="walking");
  });
  return <primitive object={model} dispose={null} />;
}
