// The trim range's maths, in seconds over a clip of a given duration: a start and an end handle
// kept at least MIN_GAP apart and inside [0, duration]. No DOM (tested in
// frontend/test/shoebox/helpers.test.ts).

export const MIN_GAP = 0.1; // the shortest clip a trim may keep, in seconds

const clamp = (x: number, lo: number, hi: number): number => Math.min(Math.max(x, lo), hi);

/** Which handle a point at `at` seconds grabs: the nearer one (a tie goes to start). */
export function nearestHandle(at: number, start: number, end: number): "start" | "end" {
  return Math.abs(at - start) <= Math.abs(at - end) ? "start" : "end";
}

/**
 * Move one handle to `at` seconds, clamped inside the clip and kept `gap` from the other, so the
 * window never collapses or crosses over. Returns the new [start, end].
 */
export function moveHandle(
  which: "start" | "end",
  at: number,
  start: number,
  end: number,
  duration: number,
  gap: number = MIN_GAP,
): [number, number] {
  const keep = Math.min(gap, duration); // a clip shorter than the gap cannot keep the gap
  if (which === "start") return [clamp(at, 0, Math.max(0, end - keep)), end];
  return [start, clamp(at, Math.min(duration, start + keep), duration)];
}
