// <shoebox-video-editor>: a video's lossless, metadata-only edits on one filmstrip. The filmstrip
// spans the clip's full media length (the server samples it ignoring the edit list), so a trimmed
// clip shows its whole range and the trim can be widened again. On it sit two trim handles (the kept
// window) and, for a Live Photo, the hero-frame marker; a larger live frame previews whatever is
// being dragged. The actions are header icons: rotate left/right (applied at once), Trim and Set
// still (applied on click); the dialog's own ✕ closes. Every edit is lossless and bumps the file's
// mtime, so the thumbnails and this filmstrip refresh.
//
// Backend: shoebox/video-stills (played duration, full media length, current window, still, the
// full-length filmstrip URLs), shoebox/video-poster (a signed frame at a media time), shoebox/video-
// edit (set the hero), shoebox/video-rotate, shoebox/video-trim. The trim maths is in video-math.ts.

import { mdiContentSave, mdiRotateLeft, mdiRotateRight } from "@mdi/js";
import { css, type CSSResultGroup, html, nothing } from "lit";

import { alertBox, iconButton, messageOf, spinner } from "./common.js";
import { type DialogWidth, ShoeboxDialog } from "./dialog.js";
import type { Item } from "./files.js";
import { moveHandle, nearestHandle } from "./video-math.js";

interface Stills {
  duration: number;
  media_duration: number;
  window: { start: number; end: number };
  still: number | null;
  frames: string[];
}

type Grab = "start" | "end" | "hero";

export class ShoeboxVideoEditor extends ShoeboxDialog {
  static properties = {
    ...ShoeboxDialog.properties,
    _stills: { state: true },
    _at: { state: true },
    _trim: { state: true },
    _window0: { state: true },
    _still0: { state: true },
    _cursor: { state: true },
    _preview: { state: true },
    _loadError: { state: true },
    _saving: { state: true },
    _rotating: { state: true },
  };

  static styles: CSSResultGroup = [
    ShoeboxDialog.styles,
    css`
      .preview { display: flex; align-items: center; justify-content: center; min-height: 30vh; background: #000;
        border-radius: var(--ha-border-radius-md, 8px); overflow: hidden; }
      .preview img { max-width: 100%; max-height: 60vh; display: block; }
      .hint { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); margin: var(--ha-space-4, 16px) 0 var(--ha-space-2, 8px); }
      /* the track reserves a lane above the strip so the hero marker sits outside the frames */
      .track { position: relative; width: 100%; margin-top: var(--ha-space-2, 8px); padding-top: 14px; touch-action: none; user-select: none; cursor: ew-resize; }
      .strip { position: relative; display: flex; width: 100%; height: 72px;
        border-radius: var(--ha-border-radius-sm, 4px); overflow: hidden; }
      .strip img { flex: 1 1 0; min-width: 0; height: 100%; object-fit: cover; pointer-events: none; display: block; }
      .veil { position: absolute; top: 0; bottom: 0; background: rgba(0, 0, 0, 0.55); pointer-events: none; }
      .handle { position: absolute; top: 0; bottom: 0; width: 12px; margin-left: -6px; cursor: ew-resize; outline: none; }
      .handle::before { content: ""; position: absolute; top: 0; bottom: 0; left: 5px; width: 2px; background: var(--primary-color); box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.5); }
      .handle::after { content: ""; position: absolute; top: 50%; left: 1px; width: 10px; height: 20px; margin-top: -10px; border-radius: 3px; background: var(--primary-color); }
      .handle:focus-visible::after { outline: 2px solid var(--primary-text-color); outline-offset: 1px; }
      /* the hero spans the whole track; its dot rides in the top lane, its line over the strip */
      .hero { position: absolute; top: 0; bottom: 0; width: 16px; margin-left: -8px; cursor: grab; outline: none; }
      .hero::before { content: ""; position: absolute; top: 14px; bottom: 0; left: 7px; width: 2px; background: var(--warning-color, #ffb300); box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.6); }
      .hero::after { content: ""; position: absolute; top: 0; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: var(--warning-color, #ffb300); box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.6); }
      .hero:focus-visible::after { outline: 2px solid var(--primary-text-color); outline-offset: 1px; }
      .times { display: flex; justify-content: space-between; color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); margin-top: var(--ha-space-2, 8px); }
      .times .hero-time { color: var(--warning-color, #ffb300); }
    `,
  ];

  declare _stills: Stills | null;
  declare _at: number;
  declare _trim: { start: number; end: number };
  declare _window0: { start: number; end: number }; // the applied window, to mute Trim when unchanged
  declare _still0: number | null; // the applied hero (media time), to mute Set still when unchanged
  declare _cursor: number;
  declare _preview: string;
  declare _loadError: string;
  declare _saving: boolean;
  declare _rotating: boolean;
  protected width: DialogWidth = "large";
  protected tall = true;
  protected get guarded(): boolean {
    return this._trimChanged || this._heroChanged || this._working;
  }
  protected primaryText = ""; // no footer: the actions are header icons, the dialog's ✕ closes
  item!: Item;
  private _seq = 0;
  private _timer?: ReturnType<typeof setTimeout>;
  private _grab: Grab | null = null;

  static create(item: Item): ShoeboxVideoEditor {
    const d = document.createElement("shoebox-video-editor");
    d.item = item;
    d.heading = item.name;
    return d;
  }

  constructor() {
    super();
    this._stills = null;
    this._at = 0;
    this._trim = { start: 0, end: 0 };
    this._window0 = { start: 0, end: 0 };
    this._still0 = null;
    this._cursor = 0;
    this._preview = "";
    this._loadError = "";
    this._saving = false;
    this._rotating = false;
  }

  connectedCallback(): void {
    super.connectedCallback();
    if (!this._stills && !this._loadError) void this._load();
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    clearTimeout(this._timer);
  }

  private get _working(): boolean {
    return this._saving || this._rotating;
  }

  private get _span(): number {
    return this._stills?.media_duration || 0;
  }

  private async _load(): Promise<void> {
    try {
      const stills = await this.host.ws<Stills>("video-stills", { path: this.item.path });
      this._stills = stills;
      this._trim = { start: stills.window.start, end: stills.window.end };
      this._window0 = { start: stills.window.start, end: stills.window.end };
      this._still0 = stills.still;
      this._at = stills.still !== null ? Math.min(stills.still, stills.media_duration) : stills.window.start;
      this._cursor = this._at;
      void this._refreshPreview();
    } catch (err) {
      this._loadError = messageOf(err);
    }
  }

  // the live frame under the cursor: poster(at=t) on the media timeline, signed by the server
  // (debounced so a drag does not ask ffmpeg for every pixel of travel)
  private _schedulePreview(at: number): void {
    this._cursor = at;
    clearTimeout(this._timer);
    this._timer = setTimeout(() => void this._refreshPreview(), 160);
  }

  private async _refreshPreview(): Promise<void> {
    const seq = ++this._seq;
    try {
      const { url } = await this.host.ws<{ url: string }>("video-poster", { path: this.item.path, at: this._cursor });
      if (seq === this._seq) this._preview = url;
    } catch {
      // keep the previous frame; an edit still reports any real error
    }
  }

  // ---- the one filmstrip: two trim handles and (Live Photo) the hero marker --------------------

  private get _strip(): HTMLElement | null {
    return this.renderRoot.querySelector(".track"); // the hit area; same width as the strip
  }

  private _fraction(clientX: number): number {
    const strip = this._strip;
    if (!strip) return 0;
    const r = strip.getBoundingClientRect();
    return Math.min(Math.max((clientX - r.left) / r.width, 0), 1);
  }

  private _nearest(at: number): Grab {
    const { start, end } = this._trim;
    let grab: Grab = nearestHandle(at, start, end);
    if (this._stills && this._stills.still !== null) {
      const best = grab === "start" ? start : end;
      if (Math.abs(at - this._at) < Math.abs(at - best)) grab = "hero";
    }
    return grab;
  }

  private _apply(at: number): void {
    const stills = this._stills;
    const grab = this._grab;
    if (!stills || !grab) return;
    if (grab === "hero") {
      this._at = Math.min(Math.max(at, 0), stills.media_duration);
      this._schedulePreview(this._at);
      return;
    }
    const [start, end] = moveHandle(grab, at, this._trim.start, this._trim.end, stills.media_duration);
    this._trim = { start, end };
    this._schedulePreview(grab === "start" ? start : end);
  }

  private _down(ev: PointerEvent): void {
    if (ev.button > 0 || !this._stills) return;
    // a press straight on a marker grabs THAT marker (so the hero, in its own lane, is never stolen
    // by a nearer trim handle); a press on the bare strip grabs the nearest marker
    const hit = ev
      .composedPath()
      .find((n): n is HTMLElement => n instanceof HTMLElement && n.dataset.grab !== undefined);
    const at = this._fraction(ev.clientX) * this._span;
    this._grab = (hit?.dataset.grab as Grab | undefined) ?? this._nearest(at);
    this._strip?.setPointerCapture?.(ev.pointerId);
    this._apply(at);
    ev.preventDefault();
  }

  private _move(ev: PointerEvent): void {
    if (this._grab && this._stills) this._apply(this._fraction(ev.clientX) * this._span);
  }

  private _up(): void {
    this._grab = null;
  }

  private _key(grab: Grab, ev: KeyboardEvent): void {
    const stills = this._stills;
    if (!stills) return;
    const step = (ev.shiftKey ? 1 : 0.1) * (ev.key === "ArrowLeft" ? -1 : ev.key === "ArrowRight" ? 1 : 0);
    if (!step) return;
    ev.preventDefault();
    this._grab = grab;
    const from = grab === "hero" ? this._at : grab === "start" ? this._trim.start : this._trim.end;
    this._apply(from + step);
    this._grab = null;
  }

  // ---- edits (each applied on its own; the dialog stays open) ----------------------------------

  private async _rotate(turns: number): Promise<void> {
    if (this._working) return;
    this._rotating = true;
    try {
      await this.host.ws("video-rotate", { path: this.item.path, turns });
      this.host.toast(this.host.t("video_rotated"));
      this.host.refreshThumb();
      await this._load(); // the display shape, poster and filmstrip all turned
    } catch (err) {
      this.host.fail(err);
    } finally {
      this._rotating = false;
    }
  }

  private get _trimChanged(): boolean {
    const eps = 0.01; // a value that has not moved from what is already applied is not a change
    return (
      Math.abs(this._trim.start - this._window0.start) > eps ||
      Math.abs(this._trim.end - this._window0.end) > eps
    );
  }

  private get _heroChanged(): boolean {
    return this._still0 !== null && Math.abs(this._at - this._still0) > 0.01;
  }

  // Trim and the hero in ONE save: applying the trim alone would reload and discard an unsaved hero
  // move (and vice versa), so whichever the user changed is written, then the editor reloads once.
  private async _save(): Promise<void> {
    if (this._working || (!this._trimChanged && !this._heroChanged)) return;
    this._saving = true;
    try {
      if (this._trimChanged) {
        const { start, end } = this._trim;
        await this.host.ws("video-trim", { path: this.item.path, start, end });
        // the file has it now, also when the hero below fails: moving the handles back is a change
        this._window0 = { start, end };
        this.host.refreshThumb();
      }
      if (this._heroChanged)
        await this.host.ws("video-edit", { path: this.item.path, seconds: this._at });
      this.host.toast(this.host.t("saved"));
      this.host.refreshThumb();
      await this._load(); // the window moved; the full length and filmstrip stay, so it can widen again
    } catch (err) {
      this.host.fail(err);
    } finally {
      this._saving = false;
    }
  }

  // ---- render ----------------------------------------------------------------------------------

  protected renderHeaderActions(): unknown {
    const t = this.host.t;
    if (!this._stills) return nothing;
    return html`
      ${iconButton({ path: mdiRotateLeft, label: t("rotate_left"), slot: "headerActionItems", v: "rotate-left",
        disabled: this._working, onClick: () => void this._rotate(-1) })}
      ${iconButton({ path: mdiRotateRight, label: t("rotate_right"), slot: "headerActionItems", v: "rotate-right",
        disabled: this._working, onClick: () => void this._rotate(1) })}
      ${iconButton({ path: mdiContentSave, label: t("save"), slot: "headerActionItems", v: "save",
        disabled: this._working || (!this._trimChanged && !this._heroChanged),
        onClick: () => void this._save() })}
    `;
  }

  protected renderBody(): unknown {
    const t = this.host.t;
    if (this._loadError) return alertBox("danger", this._loadError);
    const stills = this._stills;
    if (!stills) return spinner();
    const span = stills.media_duration || 1;
    const pct = (s: number) => (s / span) * 100;
    const live = stills.still !== null;
    return html`
      <div class="preview">${this._preview ? html`<img alt="" src=${this._preview} />` : spinner()}</div>
      <div class="hint">${t(live ? "video_edit_hint_live" : "trim_hint")}</div>
      <div class="track" @pointerdown=${this._down} @pointermove=${this._move} @pointerup=${this._up} @pointercancel=${this._up}>
        <div class="strip">
          ${stills.frames.map((url) => html`<img alt="" src=${url} />`)}
          <div class="veil" style="left: 0; width: ${pct(this._trim.start)}%"></div>
          <div class="veil" style="left: ${pct(this._trim.end)}%; right: 0"></div>
          <div class="handle" data-grab="start" style="left: ${pct(this._trim.start)}%" role="slider" tabindex="0" aria-label=${t("trim_start")}
            aria-valuemin="0" aria-valuemax=${span.toFixed(2)} aria-valuenow=${this._trim.start.toFixed(2)}
            @keydown=${(ev: KeyboardEvent) => this._key("start", ev)}></div>
          <div class="handle" data-grab="end" style="left: ${pct(this._trim.end)}%" role="slider" tabindex="0" aria-label=${t("trim_end")}
            aria-valuemin="0" aria-valuemax=${span.toFixed(2)} aria-valuenow=${this._trim.end.toFixed(2)}
            @keydown=${(ev: KeyboardEvent) => this._key("end", ev)}></div>
        </div>
        ${live
          ? html`<div class="hero" data-grab="hero" style="left: ${pct(this._at)}%" role="slider" tabindex="0" aria-label=${t("set_still")}
              aria-valuemin="0" aria-valuemax=${span.toFixed(2)} aria-valuenow=${this._at.toFixed(2)}
              @keydown=${(ev: KeyboardEvent) => this._key("hero", ev)}></div>`
          : nothing}
      </div>
      <div class="times">
        <span>${this._trim.start.toFixed(2)}–${this._trim.end.toFixed(2)} s (${(this._trim.end - this._trim.start).toFixed(2)} s)</span>
        ${live ? html`<span class="hero-time">${t("set_still")}: ${this._at.toFixed(2)} s</span>` : nothing}
      </div>
    `;
  }
}

customElements.define("shoebox-video-editor", ShoeboxVideoEditor);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-video-editor": ShoeboxVideoEditor;
  }
}
