import { useEffect, useState } from "react";
import { currentMonitor, getCurrentWindow, PhysicalPosition } from "@tauri-apps/api/window";
import { planWalk, pointAt, type Direction } from "./roam";

export function useDesktopWalk(allowed: boolean) {
  const [enabled, setEnabled] = useState(false);
  const [direction, setDirection] = useState<Direction>(0);
  const [error, setError] = useState("");
  useEffect(() => {
    setDirection(0);
    if (!enabled || !allowed) return;
    let cancelled = false;
    let timer = 0;
    const win = getCurrentWindow();
    const schedule = (fn: () => Promise<void>, ms: number) => {
      if (!cancelled) timer = window.setTimeout(() => {
        fn().catch(() => {
          if (!cancelled) {
            setEnabled(false);
            setError("Desktop movement unavailable");
          }
        });
      },ms);
    };
    async function start() {
      const [screen, size, pos, minimized, maximized] = await Promise.all([
        currentMonitor(), win.outerSize(), win.outerPosition(), win.isMinimized(), win.isMaximized()
      ]);
      if (cancelled) return;
      if (!screen || minimized || maximized || document.hidden) {
        schedule(start, 1500);
        return;
      }
      const plan = planWalk(screen.workArea, size, pos);
      if (!plan) {
        setEnabled(false);
        setError("Resize Lena smaller to walk");
        return;
      }
      setDirection(plan.direction);
      let elapsed = 0, last = performance.now();
      const step = async () => {
        if (cancelled) return;
        if (document.hidden) {
          setDirection(0);
          schedule(start, 1500);
          return;
        }
        const now = performance.now();
        elapsed += Math.min(.08, (now-last)/1000);
        last = now;
        const point = pointAt(plan, elapsed);
        await win.setPosition(new PhysicalPosition(point.x, point.y));
        if (cancelled) return;
        if (point.done) {
          setDirection(0);
          schedule(start, 9000 + Math.random()*7000);
        } else schedule(step, 16);
      };
      schedule(step, 16);
    }
    schedule(start, 800);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [allowed, enabled]);
  useEffect(() => {
    if (!enabled) return;
    const stop = () => setEnabled(false);
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") stop(); };
    window.addEventListener("keydown", escape);
    window.addEventListener("resize", stop);
    return () => {
      window.removeEventListener("keydown", escape);
      window.removeEventListener("resize", stop);
    };
  }, [enabled]);
  return { enabled, direction: enabled && allowed ? direction : 0, error,
    toggle: () => { setError(""); setEnabled(!enabled); },
    stop: () => setEnabled(false) };
}
