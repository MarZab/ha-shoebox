// The crop rectangle's maths, in fractions of the picture as shown after the turn: [left, top,
// right, bottom]. The aspect ratio `k` is width / height in fractions (aspectK turns a pixel ratio
// into it); null is free. No DOM (tested in frontend/test/shoebox/crop-math.test.ts).

import type { Box } from "./files.js";

export const MIN = 0.02;
export const STEP = 0.01; // per key press, of the picture's width or height

const clamp = (x: number, lo: number, hi: number): number => Math.min(Math.max(x, lo), hi);

/** An aspect choice: null (free), "original" (the picture's own shape) or width / height in pixels. */
export type Aspect = number | "original" | null;

export const ASPECTS: [string, Aspect][] = [
  ["free", null], ["original", "original"], ["1:1", 1], ["4:3", 4 / 3], ["3:4", 3 / 4], ["16:9", 16 / 9],
  ["9:16", 9 / 16], ["640×800", 640 / 800],
];

/** width / height in fractions for a pixel aspect ratio on a picture of natural size w × h. */
export function aspectK(aspect: Aspect, w: number, h: number): number | null {
  if (aspect === "original") return 1; // the picture's own shape, also after a turn
  return aspect ? (aspect * h) / w : null;
}

/** The rectangle turned with the picture by ±90 degrees. */
export function rotateBox(v: Box, degrees: number): Box {
  const [l, t, r, b] = v;
  return degrees > 0 ? [1 - b, l, 1 - t, r] : [t, 1 - r, b, 1 - l];
}

/** The rectangle shrunk to the ratio k around its centre, kept inside the picture. */
export function fitAspect(v: Box | null, k: number): Box {
  const [l0, t0, r0, b0] = v ?? [0, 0, 1, 1];
  const cx = (l0 + r0) / 2;
  const cy = (t0 + b0) / 2;
  let w = r0 - l0;
  let h = b0 - t0;
  if (w / h > k) w = h * k;
  else h = w / k;
  const l = clamp(cx - w / 2, 0, 1 - w);
  const t = clamp(cy - h / 2, 0, 1 - h);
  return [l, t, l + w, t + h];
}

/** An arrow key: moves the rectangle by STEP, or with Shift resizes it (right and bottom edges),
 * keeping the ratio k. */
export function keyStep(v: Box, dx: number, dy: number, resize: boolean, k: number | null): Box {
  let [l, t, r, b] = v;
  if (resize) {
    let w = Math.min(Math.max(r - l + dx * STEP, MIN), 1 - l);
    let h = Math.min(Math.max(b - t + dy * STEP, MIN), 1 - t);
    if (k) {
      // keep the ratio: follow the side the key changed, then fit inside the picture
      if (dx) h = w / k;
      else w = h * k;
      if (l + w > 1) {
        w = 1 - l;
        h = w / k;
      }
      if (t + h > 1) {
        h = 1 - t;
        w = h * k;
      }
    }
    [r, b] = [l + w, t + h];
  } else {
    const w = r - l;
    const h = b - t;
    l = clamp(l + dx * STEP, 0, 1 - w);
    t = clamp(t + dy * STEP, 0, 1 - h);
    [r, b] = [l + w, t + h];
  }
  return [l, t, r, b];
}

/** A drag: moving the rectangle (grabbed at dx, dy from its corner) or resizing it from an anchor
 * corner (a fresh one drawn from where the pointer went down). */
export type Drag =
  | { mode: "move"; dx: number; dy: number; w: number; h: number }
  | { mode: "resize"; ax: number; ay: number; fresh?: boolean };

/** What a pointer going down at x, y starts: a corner handle resizes from the opposite corner,
 * inside the rectangle moves it, elsewhere draws a new one. */
export function startDrag(v: Box | null, x: number, y: number, corner: string | undefined): Drag {
  if (corner && v) return { mode: "resize", ax: corner.includes("w") ? v[2] : v[0], ay: corner.includes("n") ? v[3] : v[1] };
  if (v && x > v[0] && x < v[2] && y > v[1] && y < v[3]) return { mode: "move", dx: x - v[0], dy: y - v[1], w: v[2] - v[0], h: v[3] - v[1] };
  return { mode: "resize", ax: x, ay: y, fresh: true };
}

/** The rectangle with the pointer at x, y; null while a fresh one is still too small to show. */
export function dragTo(d: Drag, x: number, y: number, k: number | null): Box | null {
  if (d.mode === "move") {
    const l = clamp(x - d.dx, 0, 1 - d.w);
    const t = clamp(y - d.dy, 0, 1 - d.h);
    return [l, t, l + d.w, t + d.h];
  }
  const sx = x >= d.ax ? 1 : -1;
  const sy = y >= d.ay ? 1 : -1;
  let w = Math.abs(x - d.ax);
  let h = Math.abs(y - d.ay);
  if (k) {
    if (w / Math.max(h, 1e-9) > k) w = h * k;
    else h = w / k;
    const maxW = sx > 0 ? 1 - d.ax : d.ax;
    const maxH = sy > 0 ? 1 - d.ay : d.ay;
    if (w > maxW) {
      w = maxW;
      h = w / k;
    }
    if (h > maxH) {
      h = maxH;
      w = h * k;
    }
  }
  if (d.fresh && w < MIN && h < MIN) return null;
  const l = sx > 0 ? d.ax : d.ax - w;
  const t = sy > 0 ? d.ay : d.ay - h;
  return [l, t, l + w, t + h];
}

/** A rectangle too thin to mean anything is dropped when the drag ends. */
export const tooSmall = (v: Box | null): boolean => !!v && (v[2] - v[0] < MIN || v[3] - v[1] < MIN);

/** What Save sends: null for the whole picture, else the rectangle inside it. */
export function cropToSave(box: Box | null): Box | null {
  const whole = !box || (box[0] < 0.001 && box[1] < 0.001 && box[2] > 0.999 && box[3] > 0.999);
  return whole ? null : (box.map((x) => clamp(x, 0, 1)) as Box);
}
