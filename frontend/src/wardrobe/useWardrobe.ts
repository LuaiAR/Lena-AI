import { useEffect, useMemo } from "react";
import { Mesh, MeshStandardMaterial, MeshToonMaterial, DataTexture, RedFormat, LinearFilter, Object3D, Texture, SRGBColorSpace } from "three";
import { looks } from "./looks";

// Material names from cantarella-lena.glb in the same order as the preset maps.
const slots = ["Bangs", "Hair", "Face", "Up", "Down", "Cloth"];
export const storageKey = "lena.cantarella.wardrobe.v1";

// One small diffuse ramp keeps the face softly banded under the existing lights.
const tones = new Uint8Array([22,22,24,25,28,32,38,52,84,130,149,155,197,209,217,222]);
const gradient = new DataTexture(tones, tones.length, 1, RedFormat);
gradient.minFilter = gradient.magFilter = LinearFilter;
gradient.needsUpdate = true;
type WardrobeMaterial = MeshStandardMaterial | MeshToonMaterial;

async function loadMap(url: string, index: number) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("Missing wardrobe texture");
  const blob = await response.blob();
  const bitmap = await createImageBitmap(blob, {
    resizeWidth: slots[index] === "Face" ? 2048 : 1024,
    resizeQuality: "high", premultiplyAlpha: "none", colorSpaceConversion: "none"
  });
  const texture = new Texture(bitmap);
  texture.flipY = false;
  texture.colorSpace = SRGBColorSpace;
  texture.needsUpdate = true;
  return texture;
}

function release(maps: Texture[]) {
  for (const map of maps) {
    map.dispose();
    map.image.close();
  }
}

export function useWardrobe(model: Object3D, name: string, report: (value: string) => void) {
  const wardrobe = useMemo(() => {
    const bindings: {material: WardrobeMaterial, index: number, original: Texture}[] = [];
    // SkeletonUtils clones share GLTF materials. Isolate only the wardrobe slots.
    model.traverse(node => {
      if (!(node instanceof Mesh)) return;
      function isolate(material: WardrobeMaterial) {
        const index = slots.indexOf(material.name);
        if (index < 0 || !material.map) return material;
        const copy = material.name === "Face"
          ? new MeshToonMaterial({ name: "Face", map: material.map, gradientMap: gradient,
              side: material.side, color: material.color })
          : material.clone();
        bindings.push({material: copy, index, original: material.map});
        return copy;
      }
      node.material = Array.isArray(node.material) ? node.material.map(isolate) : isolate(node.material);
    });
    let active: Texture[] = [];
    return {
      apply(maps: Texture[]) {
        for (const {material, index, original} of bindings) material.map = maps[index] ?? original;
        release(active);
        active = maps;
      },
      dispose() {
        this.apply([]);
        bindings.forEach(({material}) => material.dispose());
      },
      ready: new Set(bindings.map(b => b.index)).size === slots.length
    };
  }, [model]);

  useEffect(() => () => wardrobe.dispose(), [wardrobe]);
  useEffect(() => {
    let cancelled = false;
    const look = looks.find(item => item.name === name);
    function commit(maps: Texture[]) {
      wardrobe.apply(maps);
      report("");
      try { localStorage.setItem(storageKey, name); } catch { /* session only */ }
    }
    if (!look) { commit([]); return; }
    if (!wardrobe.ready) { report("Model materials unavailable"); return; }
    report("Changing look...");
    void Promise.allSettled(look.maps.map(loadMap)).then(results => {
      const maps = results.flatMap(r => r.status === "fulfilled" ? [r.value] : []);
      if (cancelled || maps.length !== slots.length) {
        release(maps);
        if (!cancelled) report("Could not load look. Previous look kept.");
      } else commit(maps);
    });
    return () => { cancelled = true; };
  }, [wardrobe, name, report]);
}
