// <shoebox-crop>: turn a picture and draw, move and resize a crop rectangle on it, optionally at a
// fixed aspect ratio, with a live preview. Works in fractions of the picture as shown after the
// turn (what the shoebox/edit command takes). The turn happens here only; the caller saves it with
// the crop. The maths is in crop-math.ts.
// Properties: src (picture URL), box ([left, top, right, bottom] or null), aspect (width / height
// in pixels, "original" or null for free), turn (degrees clockwise, read-only; rotate(±90) changes
// it), label (above the preview), keyLabel (the picture's name for screen readers).
// Slot "controls": shown left of the preview, above the picture.
// Keyboard, on the focused picture: arrow keys move the rectangle, Shift with arrow keys resizes it
// (right and bottom edges); a rectangle over the whole picture appears with the first key.

import { css, html, LitElement, type PropertyValues } from "lit";

import { type Aspect, aspectK, type Drag, dragTo, fitAspect, keyStep, rotateBox, startDrag, tooSmall } from "./crop-math.js";
import type { Box } from "./files.js";

export class ShoeboxCrop extends LitElement {
  static properties = {
    label: {},
    keyLabel: { attribute: false },
    _value: { state: true },
  };

  static styles = css`
    :host { display: grid; grid-template-columns: 1fr 1fr; grid-template-areas: "controls side" "stage stage";
      gap: var(--ha-space-3, 12px) var(--ha-space-4, 16px); align-items: start; }
    .controls { grid-area: controls; min-width: 0; }
    .stage { grid-area: stage; justify-self: center; position: relative; display: inline-block; touch-action: none;
      user-select: none; cursor: crosshair; line-height: 0; margin: 12px; max-width: calc(100% - 24px); outline: none; }
    .stage:focus-visible .clip { outline: 2px solid var(--primary-color); outline-offset: 4px; }
    .clip { position: relative; overflow: hidden; border-radius: var(--ha-border-radius-sm, 4px); }
    /* the dialog's header, controls, preview and footer take about 440 px: the picture gets the rest */
    img { display: block; max-width: min(100%, 900px); max-height: max(200px, calc(100vh - 440px)); pointer-events: none; }
    .box, .frame { position: absolute; box-sizing: border-box; }
    .box { border: 2px solid var(--primary-color); box-shadow: 0 0 0 9999px rgba(0, 0, 0, 0.5); }
    .frame { cursor: move; }
    .box[hidden], .frame[hidden] { display: none; }
    .box::before, .box::after { content: ""; position: absolute; border: 0 solid rgba(255, 255, 255, 0.45); pointer-events: none; }
    .box::before { left: 33.33%; right: 33.33%; top: 0; bottom: 0; border-left-width: 1px; border-right-width: 1px; }
    .box::after { top: 33.33%; bottom: 33.33%; left: 0; right: 0; border-top-width: 1px; border-bottom-width: 1px; }
    .h { position: absolute; width: 22px; height: 22px; background: var(--primary-color);
      border: 2px solid var(--card-background-color); border-radius: 50%; box-sizing: border-box; z-index: 1; }
    .nw { left: -12px; top: -12px; cursor: nwse-resize; } .ne { right: -12px; top: -12px; cursor: nesw-resize; }
    .sw { left: -12px; bottom: -12px; cursor: nesw-resize; } .se { right: -12px; bottom: -12px; cursor: nwse-resize; }
    .side { grid-area: side; display: flex; flex-direction: column; gap: var(--ha-space-2, 8px); align-items: center;
      color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); }
    canvas { width: 100%; height: 160px; object-fit: contain; }
    @media (max-width: 600px) { canvas { height: 120px; } }
  `;

  declare label: string;
  declare keyLabel: string;
  declare _value: Box | null;

  private _aspect: Aspect = null;
  private _turn = 0;
  private _shown = ""; // the picture on the stage: the URL given, or the turned one
  private _url: string | null = null; // the turned picture's object URL
  private _source = new Image(); // the picture as given; the stage shows it turned
  private _drag: Drag | null = null;

  constructor() {
    super();
    this.label = "";
    this.keyLabel = "";
    this._value = null;
  }

  private get _img(): HTMLImageElement | null {
    return this.renderRoot.querySelector("img");
  }

  set src(url: string) {
    this._turn = 0;
    this._source.src = url;
    this._shown = url;
    this.requestUpdate();
  }

  get turn(): number {
    return this._turn;
  }

  get box(): Box | null {
    return this._value ? [...this._value] : null;
  }

  set box(b: Box | null) {
    this._value = b ? [...b] : null;
  }

  set aspect(a: Aspect) {
    this._aspect = a || null;
    this._applyAspect();
  }

  get natural(): [number, number] {
    return [this._img?.naturalWidth || 1, this._img?.naturalHeight || 1];
  }

  /** Turn the picture shown by ±90 degrees; the crop rectangle turns with it. */
  async rotate(degrees: number): Promise<void> {
    if (this._value) this._value = rotateBox(this._value, degrees);
    this._turn = (this._turn + degrees + 360) % 360;
    if (!this._source.complete) {
      // also when it cannot be loaded: the viewer's buttons wait for this turn
      await new Promise((ok) => {
        this._source.addEventListener("load", ok, { once: true });
        this._source.addEventListener("error", ok, { once: true });
      });
    }
    const { naturalWidth: w, naturalHeight: h } = this._source;
    if (!w || !h) return; // it did not load: there is nothing to draw, and the turn counts
    const quarter = this._turn % 180 !== 0;
    const canvas = document.createElement("canvas");
    canvas.width = quarter ? h : w;
    canvas.height = quarter ? w : h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.translate(canvas.width / 2, canvas.height / 2);
    ctx.rotate((this._turn * Math.PI) / 180);
    ctx.drawImage(this._source, -w / 2, -h / 2);
    const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, "image/jpeg", 0.9));
    if (!blob) return;
    if (this._url) URL.revokeObjectURL(this._url);
    this._url = URL.createObjectURL(blob);
    this._shown = this._url; // its load event re-applies the aspect and draws
    this.requestUpdate();
  }

  // the turned picture is an object URL: free it when the editor closes
  disconnectedCallback(): void {
    super.disconnectedCallback();
    if (this._url) URL.revokeObjectURL(this._url);
    this._url = null;
  }

  private _k(): number | null {
    const [w, h] = this.natural;
    return aspectK(this._aspect, w, h);
  }

  private _applyAspect(): void {
    const k = this._k();
    if (!k || !this._img?.naturalWidth) return;
    this._value = fitAspect(this._value, k);
  }

  private _key(e: KeyboardEvent): void {
    const dx = ({ ArrowLeft: -1, ArrowRight: 1 } as Record<string, number>)[e.key] || 0;
    const dy = ({ ArrowUp: -1, ArrowDown: 1 } as Record<string, number>)[e.key] || 0;
    if (!dx && !dy) return;
    e.preventDefault();
    e.stopPropagation(); // not the viewer's previous and next
    if (!this._value) {
      this._value = [0, 0, 1, 1];
      this._applyAspect();
    }
    this._value = keyStep(this._value!, dx, dy, e.shiftKey, this._k());
  }

  private _point(e: PointerEvent): [number, number] {
    const r = this._img!.getBoundingClientRect();
    return [Math.min(Math.max((e.clientX - r.left) / r.width, 0), 1), Math.min(Math.max((e.clientY - r.top) / r.height, 0), 1)];
  }

  private _down(e: PointerEvent): void {
    if (e.button > 0) return;
    const [x, y] = this._point(e);
    const corner = (e.composedPath()[0] as HTMLElement | undefined)?.dataset?.c;
    this._drag = startDrag(this._value, x, y, corner);
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    e.preventDefault();
  }

  private _move(e: PointerEvent): void {
    if (!this._drag) return;
    const [x, y] = this._point(e);
    const next = dragTo(this._drag, x, y, this._k());
    if (next) this._value = next;
  }

  private _up(): void {
    if (!this._drag) return;
    this._drag = null;
    if (tooSmall(this._value)) this._value = null;
  }

  private _loaded(): void {
    this._applyAspect();
    this._draw();
  }

  protected updated(changed: PropertyValues): void {
    super.updated(changed);
    this._draw();
  }

  // the preview: the rectangle's part of the picture on the side
  private _draw(): void {
    const img = this._img;
    const canvas = this.renderRoot.querySelector("canvas");
    if (!img || !canvas || !img.complete || !img.naturalWidth) return;
    const [nw, nh] = this.natural;
    const [l, t, r, b] = this._value ?? [0, 0, 1, 1];
    const sw = (r - l) * nw;
    const sh = (b - t) * nh;
    const scale = Math.min(480 / sw, 480 / sh, 1);
    canvas.width = Math.max(1, Math.round(sw * scale));
    canvas.height = Math.max(1, Math.round(sh * scale));
    canvas.getContext("2d")?.drawImage(img, l * nw, t * nh, sw, sh, 0, 0, canvas.width, canvas.height);
  }

  render() {
    const v = this._value;
    const place = v
      ? `left: ${v[0] * 100}%; top: ${v[1] * 100}%; width: ${(v[2] - v[0]) * 100}%; height: ${(v[3] - v[1]) * 100}%`
      : "";
    return html`
      <div class="controls"><slot name="controls"></slot></div>
      <div class="stage" tabindex="0" role="application" aria-label=${this.keyLabel}
        @pointerdown=${this._down} @pointermove=${this._move} @pointerup=${this._up} @pointercancel=${this._up}
        @keydown=${this._key}>
        <div class="clip"><img alt="" src=${this._shown} @load=${this._loaded} /><div class="box" ?hidden=${!v} style=${place}></div></div>
        <div class="frame" ?hidden=${!v} style=${place}>
          <span class="h nw" data-c="nw"></span><span class="h ne" data-c="ne"></span>
          <span class="h sw" data-c="sw"></span><span class="h se" data-c="se"></span>
        </div>
      </div>
      <div class="side"><span class="label">${this.label}</span><canvas width="1" height="1"></canvas></div>
    `;
  }
}

if (!customElements.get("shoebox-crop")) customElements.define("shoebox-crop", ShoeboxCrop);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-crop": ShoeboxCrop;
  }
}
