// Physical pixels throughout, including displays to the left of the primary monitor.
type Point = { x: number; y: number };
type Size = { width: number; height: number };
type Area = { position: Point; size: Size };
export type Direction = -1 | 0 | 1;

export function planWalk(area: Area, size: Size, position: Point) {
  const left = area.position.x;
  const right = left + area.size.width - size.width;
  const bottom = area.position.y + area.size.height - size.height;
  if (right - left < 48 || bottom < area.position.y) return null;
  const x = Math.max(left, Math.min(right, position.x));
  const y = Math.max(area.position.y, Math.min(bottom, position.y));
  const direction: Direction = x < (left + right) / 2 ? 1 : -1;
  const speed = size.height * .52;
  const distance = Math.min(speed * 4.8, direction > 0 ? right-x : x-left);
  return { x, y, direction, speed, distance };
}

export function pointAt(plan: NonNullable<ReturnType<typeof planWalk>>, seconds: number) {
  // Leave time to turn before the first step. Slow into the last foot plant.
  const duration = plan.distance / plan.speed + .22;
  const ramp = Math.min(.22, duration / 2);
  const t = Math.min(duration, Math.max(0, seconds - .31));
  const v = plan.distance / (duration-ramp);
  const distance = t < ramp ? v*t*t/(2*ramp)
    : t > duration-ramp ? plan.distance - v*(duration-t)**2/(2*ramp)
    : v*(t-ramp/2);
  return { x: Math.round(plan.x + plan.direction * distance), y: plan.y, done: t >= duration };
}
