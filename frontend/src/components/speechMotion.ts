import { type Mesh, type AnimationClip, type Object3D } from "three";

type Packet = { type: "speech_motion"; id: string; startMs: number; fps: number; frames: number[][] };
let active: Packet | undefined;

export function speechEvent(event: Packet | { type: "speech_end"; id?: string }) {
  if (event.type === "speech_end") {
    if (!event.id || active?.id === event.id) active = undefined;
  } else if (Number.isFinite(event.startMs) && event.fps > 0 && Array.isArray(event.frames)) {
    active = event;
  }
}

export function weightsAt(now: number) {
  const w: number[] = Array(active?.frames[0]?.length === 8 ? 8 : 4).fill(0);
  if (!active) return w;
  const index = (now - active.startMs) * active.fps / 1000;
  if (index < 0 || index >= active.frames.length) return w;
  const i = Math.floor(index);
  const a = active.frames[i], b = active.frames[i + 1] ?? w;
  for (let j = 0; j < w.length; j++) w[j] = (a[j] + (b[j] - a[j]) * (index - i)) / 255;
  return w;
}


// Use the same timed speech packets as the original voice pipeline.
export function createMouth(model: Object3D, _dialogue: AnimationClip) {
  const mesh = model.getObjectByName("Cantarella_Face") as Mesh;
  const values = mesh.morphTargetInfluences!;
  const indices = ["Aa", "E", "O", "U", "A", "I", "M_OpenSmall", "M_Nutcracker"].map(key => mesh.morphTargetDictionary![key]);
  const saved: number[] = [];
  function restore() {
    saved.forEach((v,i) => { values[indices[i]] = v; });
    saved.length = 0;
  }
  function apply(now: number) {
    restore();
    const w = weightsAt(now);
    indices.forEach((index,i) => {
      saved.push(values[index]);
      values[index] = (w[i] ?? 0) * (w.length === 4 && i === 3 ? .32 : 1);
    });
  }
  return Object.assign(apply, { restore });
}
