import { type Mesh, type Object3D } from "three";
import type { CharacterState } from "../store";

export const faces = ["warm", "curious", "surprised", "concerned", "focused"] as const;
export type Face = typeof faces[number];
export type Mood = Face | "neutral";

// Interpret Lena's own words locally. Never retain dialogue or infer the user's mood.
export function classify(line: string): Mood {
  const text = line.toLowerCase().replace(/[Ã¢â‚¬â„¢]/g, "'").replace(/https?:\/\/\S+/g, "");
  if (/\b(no problem|no worries|nothing to worry about|no errors?|not a problem)\b/.test(text) &&
      !/\b(but|however|failed|sorry)\b/.test(text)) return "warm";
  if (/\b(sorry|unfortunately|failed|failure|trouble|lost|upset|sad|hurt|pain|worried|difficult|warning|careful|unsafe|dangerous|can't|couldn't|unable|not working|not good|not great|error|concerned|bad news)\b/.test(text)) return "concerned";
  if (/\b(wow|whoa|oh my|unexpected|surprising|surprised|incredible|amazing)\b/.test(text) || /\breally\?/.test(text)) return "surprised";
  if (/\?|\b(curious|wondering|interesting|let's explore|i wonder)\b/.test(text)) return "curious";
  if (/\b(hi|hey|hello|good morning|good evening|thanks|thank you|welcome|pleasure|happy|glad|congratulations|wonderful|great|perfect|excellent|well done|good news|brilliant|successfully|lovely|delighted)\b/.test(text)) return "warm";
  if (/\b(checking|processing|working on|looking into|reviewing|analysing|analyzing)\b/.test(text)) return "focused";
  return "neutral";
}

let cue: { mood: Mood; at: number; voiced: boolean } | undefined;
export function reactToReply(text: string, voiced: boolean, now = performance.now()) {
  const mood = classify(text);
  if (mood === "neutral" && cue && now - cue.at < 1200) return;
  cue = { mood, at: now, voiced };
}
export function clearReaction() { cue = undefined; }

export function reaction(state: CharacterState, now = performance.now()): [Mood, number] {
  if (state === "thinking") return ["curious", .48];
  if (state === "working") return ["focused", .65];
  if (cue) {
    const age = now - cue.at;
    const duration = cue.mood === "surprised" ? 1350 : cue.voiced ? 3400 : 4200;
    if (age >= 0 && age < duration && cue.mood !== "neutral") {
      const peak = cue.mood === "surprised" ? 340 : 980;
      return [cue.mood, age < peak ? 1 : Math.pow((duration-age)/(duration-peak), .75)];
    }
  }
  return state === "listening" ? ["focused", .32] : ["neutral", 0];
}


const poses: Record<Mood, Record<string, number>> = {
  neutral: {},
  warm: { B_Happy: .55, M_Smile_L: .42, M_Smile_R: .39 },
  concerned: { M_Ennui_L: .14, M_Ennui_R: .14, B_Sad: .43, E_Sad: .26, Pupil_Down: .13 },
  focused: { E_Focus: .35, Pupil_Down: .12 },
  curious: { B_Up_Add: .46, Pupil_L: .18, Pupil_Up: .12 },
  surprised: { B_Up_Add: .8, M_OpenSmall: .34 },
};

export function createExpression(model: Object3D) {
  const controls = ["Cantarella_Face", "Cantarella_Eye"].flatMap(name => {
    const mesh = model.getObjectByName(name) as Mesh;
    return Object.entries(mesh.morphTargetDictionary!).map(([key,index]) =>
      ({ key, index, values: mesh.morphTargetInfluences!, base: 0, weight: 0 }));
  });
  let applied = false;
  function restore() {
    if (applied) for (const c of controls) c.values[c.index] = c.base;
    applied = false;
  }
  function apply(mood: Mood, intensity: number, dt: number, talking: boolean) {
    restore();
    const fade = 1 - Math.exp(-Math.min(dt,.08) * (mood === "surprised" ? 16 : 8));
    const blink = controls.find(c => c.key === "E_Close")!;
    const closed = blink.values[blink.index];
    for (const c of controls) {
      c.base = c.values[c.index];
      c.weight += ((poses[mood][c.key] ?? 0) * intensity - c.weight) * fade;
      if (talking && c.key === "M_OpenSmall") continue;
      const gain = c.key.startsWith("E_") ? 1 - closed : 1;
      c.values[c.index] = Math.min(1, c.base + gain * c.weight * (talking && c.key.startsWith("M_") ? .34 : 1));
    }
    applied = true;
  }
  return { apply, restore };
}
