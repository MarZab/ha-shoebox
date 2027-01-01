// The picture viewer and editor: a picture with previous and next (buttons and arrow keys), its
// size and format; Edit turns and crops it (<shoebox-crop>), saved together with Save, dropped
// with Cancel or Escape. The ⋮ menu downloads, renames, moves and deletes it.

import {
  mdiAspectRatio,
  mdiChevronLeft,
  mdiChevronRight,
  mdiClose,
  mdiContentSave,
  mdiDeleteOutline,
  mdiDotsVertical,
  mdiDownloadOutline,
  mdiFolderMoveOutline,
  mdiImageBrokenVariant,
  mdiImageEditOutline,
  mdiMenuDown,
  mdiMonitorEye,
  mdiRenameOutline,
  mdiRestore,
  mdiRotateLeft,
  mdiRotateRight,
} from "@mdi/js";
import { css, type CSSResultGroup, html, nothing } from "lit";

import { alertBox, iconButton, menuItem, messageOf, selected, spinner } from "./common.js";
import "./crop.js";
import type { ShoeboxCrop } from "./crop.js";
import { ASPECTS, cropToSave } from "./crop-math.js";
import { type DialogWidth, inField, ShoeboxDialog } from "./dialog.js";
import { base, type Item, type PictureInfo, sizeText } from "./files.js";

export class ShoeboxViewer extends ShoeboxDialog {
  static properties = {
    ...ShoeboxDialog.properties,
    _current: { state: true },
    _info: { state: true },
    _loadError: { state: true },
    _cropMode: { state: true },
    _aspectKey: { state: true },
    _saving: { state: true },
    _broken: { state: true },
  };

  static styles: CSSResultGroup = [
    ShoeboxDialog.styles,
    css`
      .viewer { display: flex; align-items: center; justify-content: center; min-height: 40vh; position: relative; }
      /* the dialog fills the screen: the picture in the middle */
      @media (max-width: 450px) { .viewer { min-height: 65vh; } }
      .viewer img { max-width: 100%; max-height: 70vh; display: block; border-radius: var(--ha-border-radius-sm, 4px); }
      .viewer .broken { font-size: 96px; color: var(--secondary-text-color); }
      .viewer .nav { position: absolute; top: 50%; transform: translateY(-50%); background: rgba(var(--rgb-card-background-color, 255, 255, 255), 0.6); border-radius: 50%; }
      .viewer .prev { left: 0; } .viewer .next { right: 0; }
      .meta { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); margin-top: var(--ha-space-2, 8px); text-align: center; overflow-wrap: anywhere; }
      .chips { display: flex; flex-wrap: wrap; gap: 6px; margin: var(--ha-space-3, 12px) 0; align-items: center; }
      .chips .lbl { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); margin-inline-end: 4px; }
    `,
  ];

  declare _current: Item;
  declare _info: PictureInfo | null;
  declare _loadError: string;
  declare _cropMode: boolean;
  declare _aspectKey: string;
  declare _saving: boolean;
  declare _broken: boolean;
  protected width: DialogWidth = "large";
  protected tall = true;
  protected get guarded(): boolean {
    return this._cropMode;
  }
  private _seq = 0;
  private _turning = false; // a turn or a save is running

  static create(item: Item): ShoeboxViewer {
    const d = document.createElement("shoebox-viewer");
    d._current = item;
    d.heading = item.name;
    return d;
  }

  constructor() {
    super();
    this._info = null;
    this._loadError = "";
    this._cropMode = false;
    this._aspectKey = "free";
    this._saving = false;
    this._broken = false;
  }

  connectedCallback(): void {
    super.connectedCallback();
    if (!this._info && !this._loadError) void this.load(this._current);
  }

  private get _images(): Item[] {
    return this.host.items.filter((i) => i.type === "image");
  }

  private get _crop(): ShoeboxCrop | null {
    return this.renderRoot.querySelector("shoebox-crop");
  }

  /** Shows a picture (the first, or the previous or next). */
  async load(it: Item): Promise<void> {
    const seq = ++this._seq;
    this._current = it;
    this._info = null;
    this._loadError = "";
    this._broken = false;
    this.heading = it.name;
    this._cropMode = false;
    let got: PictureInfo;
    try {
      got = await this.host.ws<PictureInfo>("info", { path: it.path });
    } catch (err) {
      if (seq === this._seq) this._loadError = messageOf(err);
      return;
    }
    if (seq !== this._seq) return; // the user went on to another picture
    this._info = got;
  }

  private _step(dir: -1 | 1): void {
    const list = this._images;
    const idx = list.findIndex((i) => i.path === this._current.path);
    if (idx < 0) return;
    const next = list[idx + dir];
    if (next) void this.load(next);
  }

  private _edit(): void {
    this._cropMode = true;
    this._aspectKey = "free";
  }

  private async _turn(degrees: number): Promise<void> {
    if (this._turning) return;
    this._turning = true;
    try {
      await this._crop?.rotate(degrees);
    } finally {
      this._turning = false;
    }
  }

  private _aspect(ev: Event): void {
    const key = selected(ev);
    const found = ASPECTS.find(([k]) => k === key);
    if (!found) return;
    this._aspectKey = key;
    if (this._crop) this._crop.aspect = found[1];
  }

  private async _save(): Promise<void> {
    const crop = this._crop;
    if (!crop || this._turning) return;
    this._turning = true; // a second click while saving would turn the picture twice
    this._saving = true;
    try {
      this._info = await this.host.ws<PictureInfo>("edit", { path: this._current.path, rotate: crop.turn, crop: cropToSave(crop.box) });
      this._cropMode = false;
      this.host.refreshThumb();
    } catch (err) {
      this.host.fail(err);
    } finally {
      this._saving = false;
      this._turning = false;
    }
  }

  private _more(ev: Event): void {
    const it: Item = { ...this._current, type: "image" };
    const v = selected(ev);
    if (v === "download") void this.host.download(it);
    else if (v === "rename") this.host.rename(it, (p) => p && void this.load({ ...this._current, path: p, name: base(p) }));
    else if (v === "move") void this.host.move(it, () => this.close());
    else if (v === "delete") this.host.confirmDelete(it, () => this.close());
  }

  // Escape in the editor goes back to the picture (dropping the turn and crop), not out of the viewer
  private _escape = {
    handleEvent: (ev: KeyboardEvent): void => {
      if (ev.key === "Escape" && this._cropMode && !this._turning) {
        ev.preventDefault();
        ev.stopPropagation();
        this._cropMode = false;
      }
    },
    capture: true,
  };

  private _arrows = (ev: KeyboardEvent): void => {
    if (this._cropMode || this._turning || inField(ev)) return;
    if (ev.key === "ArrowLeft") this._step(-1);
    if (ev.key === "ArrowRight") this._step(1);
  };

  protected firstUpdated(changed: Map<PropertyKey, unknown>): void {
    super.firstUpdated(changed);
    this.dialog?.addEventListener("keydown", this._escape, { capture: true });
    this.dialog?.addEventListener("keydown", this._arrows);
  }

  protected renderHeaderActions(): unknown {
    const t = this.host.t;
    if (this._cropMode) {
      // editing a picture: its turn, reset, cancel and save are header icons, like the video editor
      const busy = this._turning || this._saving;
      return html`${iconButton({ path: mdiRotateLeft, label: t("rotate_left"), slot: "headerActionItems", v: "turn-left",
          disabled: busy, onClick: () => void this._turn(-90) })}
        ${iconButton({ path: mdiRotateRight, label: t("rotate_right"), slot: "headerActionItems", v: "turn-right",
          disabled: busy, onClick: () => void this._turn(90) })}
        ${iconButton({ path: mdiRestore, label: t("reset"), slot: "headerActionItems", v: "reset",
          disabled: busy, onClick: () => { if (this._crop) this._crop.box = null; } })}
        ${iconButton({ path: mdiClose, label: t("cancel"), slot: "headerActionItems", v: "cancel-crop",
          disabled: busy, onClick: () => { this._cropMode = false; } })}
        ${iconButton({ path: mdiContentSave, label: t("save"), slot: "headerActionItems", v: "save-crop",
          disabled: busy, onClick: () => void this._save() })}`;
    }
    const write = this._current.write === true; // the server checks it too
    return html`${iconButton({ path: mdiMonitorEye, label: t("display_try"), slot: "headerActionItems", v: "display",
        onClick: () => this.host.openDisplay({ ...this._current, type: "image" }) })}
      ${write
        ? iconButton({ path: mdiImageEditOutline, label: t("edit"), slot: "headerActionItems", v: "edit",
            disabled: !this._info?.editable || this._cropMode, onClick: () => this._edit() })
        : nothing}
      <ha-dropdown slot="headerActionItems" placement="bottom-end" @wa-select=${this._more}>
        ${iconButton({ path: mdiDotsVertical, label: t("menu"), slot: "trigger" })}
        ${menuItem("download", mdiDownloadOutline, t("download"))}
        ${write
          ? html`${menuItem("rename", mdiRenameOutline, t("rename"))} ${menuItem("move", mdiFolderMoveOutline, t("move"))}
              ${menuItem("delete", mdiDeleteOutline, t("delete"), true)}`
          : nothing}
      </ha-dropdown>`;
  }

  private _renderView(info: PictureInfo): unknown {
    const t = this.host.t;
    const list = this._images;
    const idx = list.findIndex((i) => i.path === this._current.path);
    const cur = this._current;
    return html`<div class="viewer">
        ${this._broken
          ? html`<wa-icon class="broken" .path=${mdiImageBrokenVariant} label=${cur.name}></wa-icon>`
          : html`<img alt=${cur.name} src=${info.view} @error=${() => (this._broken = true)} />`}
        ${idx > 0 ? iconButton({ path: mdiChevronLeft, label: t("previous"), class: "nav prev", v: "prev", onClick: () => this._step(-1) }) : nothing}
        ${idx >= 0 && idx < list.length - 1
          ? iconButton({ path: mdiChevronRight, label: t("next"), class: "nav next", v: "next", onClick: () => this._step(1) })
          : nothing}
      </div>
      <div class="meta">
        ${this.host.shown(cur.path)} · ${info.width} × ${info.height} · ${info.format || ""}${cur.size ? ` · ${sizeText(cur.size)}` : ""}
      </div>`;
  }

  private _aspectLabel(k: string): string {
    const t = this.host.t;
    return k === "free" ? t("free") : k === "original" ? t("original") : k;
  }

  // the turn and the crop are made here and saved together; Cancel drops both
  private _renderCrop(info: PictureInfo): unknown {
    const t = this.host.t;
    return html`<shoebox-crop .src=${info.base} .box=${info.crop} .label=${t("preview")} .keyLabel=${t("crop_keys")}>
      <div slot="controls">
        <div class="chips">
          <span class="lbl">${t("aspect")}</span>
          <ha-dropdown placement="bottom-start" id="aspect" @wa-select=${this._aspect}>
            <ha-button slot="trigger" size="s" appearance="plain"
              ><wa-icon slot="start" .path=${mdiAspectRatio}></wa-icon><span id="aspect-label">${this._aspectLabel(this._aspectKey)}</span
              ><wa-icon slot="end" .path=${mdiMenuDown}></wa-icon
            ></ha-button>
            ${ASPECTS.map(([k]) => html`<ha-dropdown-item value=${k}>${this._aspectLabel(k)}</ha-dropdown-item>`)}
          </ha-dropdown>
        </div>
      </div>
    </shoebox-crop>`;
  }

  protected renderBody(): unknown {
    if (this._loadError) return alertBox("danger", this._loadError);
    const info = this._info;
    if (!info) return spinner();
    return this._cropMode ? this._renderCrop(info) : this._renderView(info);
  }

}

customElements.define("shoebox-viewer", ShoeboxViewer);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-viewer": ShoeboxViewer;
  }
}
