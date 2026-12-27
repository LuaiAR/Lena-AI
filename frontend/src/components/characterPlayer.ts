import { AnimationMixer, type AnimationClip, type Object3D } from "three";
import type { CharacterState } from "../store";

export const clips = ["idle", "talking", "thinking", "smiling", "walking", "reading"] as const;
export type Clip = typeof clips[number];
export const live: Record<CharacterState, Clip> = {
  idle: "idle", speaking: "talking", thinking: "thinking",
  listening: "smiling", working: "reading",
};

export function createPlayer(model: Object3D, animations: AnimationClip[]) {
  const mixer = new AnimationMixer(model);
  const actions = clips.map(name => {
    const clip = animations.find(c => c.name === name);
    if (!clip) throw new Error("Missing Cantarella animation " + name);
    return mixer.clipAction(clip);
  });
  // Overlap the end of the recorded line with its opening for longer replies.
  const dialogue = actions[1].getClip();
  actions.push(mixer.clipAction(dialogue.clone()));
  let current = -1;
  let transition = 1;
  let initial = actions.map(() => 0);
  function select(index: number) {
    initial = actions.map(a => a.isRunning() ? a.getEffectiveWeight() : 0);
    transition = current < 0 ? 1 : 0;
    current = index;
    const action = actions[index];
    if (!action.isRunning()) action.reset().setEffectiveWeight(0).play();
  }
  return {
    update(name: Clip, delta: number) {
      const index = clips.indexOf(name);
      if (index === 1 && (current === 1 || current === clips.length)) {
        if (actions[current].time >= dialogue.duration - 0.52)
          select(current === 1 ? clips.length : 1);
      } else if (current !== index) select(index);
      const dt = Math.min(delta, 0.08);
      transition = Math.min(1, transition + dt / 0.4);
      const blend = transition * transition * (3 - 2 * transition);
      actions.forEach((action, i) => {
        const weight = initial[i] * (1 - blend) + (current === i ? blend : 0);
        if (weight > 0 || current === i) action.setEffectiveWeight(weight);
        else if (action.isRunning()) action.stop();
      });
      mixer.update(dt);
    },
    dispose() {
      mixer.stopAllAction();
      current = -1; // StrictMode may remount this same player.
    },
  };
}
