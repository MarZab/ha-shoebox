// "Preview": every option of a rotation's device URL, tried on one picture. Knobs on the left, the
// prepared picture on the right, and the parameters to put on the device URL below. The preview
// comes from the render view, which takes the same options, through a signed URL; the latest
// change wins. The knobs' data is in display-params.ts.

import "@home-assistant/webawesome/dist/components/option/option.js";
import "@home-assistant/webawesome/dist/components/select/select.js";
import { css, type CSSResultGroup, html, nothing, type TemplateResult } from "lit";

import "../kit/ha/slider.js";
import { alertBox, messageOf, valueOf } from "./common.js";
import { type DialogWidth, ShoeboxDialog } from "./dialog.js";
import { changeKnobs, deviceParams, initialKnobs, type Knobs, paramText, PRESETS, renderQuery } from "./display-params.js";
import { type Item, RENDER_URL, sizeText } from "./files.js";
import type { Key } from "./i18n.js";

const DEBOUNCE_MS = 300;

const options = (list: [string, string][]): TemplateResult[] => list.map(([value, label]) => html`<wa-option value=${value}>${label}</wa-option>`);

export class ShoeboxDisplay extends ShoeboxDialog {
  static properties = {
    ...ShoeboxDialog.properties,
    _data: { state: true },
    _picture: { state: true },
    _meta: { state: true },
    _problem: { state: true },
  };

  static styles: CSSResultGroup = [
    ShoeboxDialog.styles,
    css`
      .display { display: grid; grid-template-columns: minmax(260px, 1fr) minmax(0, 1.6fr); gap: var(--ha-space-6, 24px); align-items: start; }
      @media (max-width: 700px) { .display { grid-template-columns: 1fr; } .display-out { position: static; } }
      .display-out { position: sticky; top: 0; }
      .display-preview { display: flex; align-items: center; justify-content: center; min-height: 200px; border-radius: var(--ha-border-radius-md, 8px);
        background: var(--secondary-background-color); overflow: hidden; }
      .display-preview img { display: block; max-width: 100%; max-height: 60vh; image-rendering: pixelated; }
      .display-preview wa-callout { margin: var(--ha-space-4, 16px); }
      .display-meta { margin: var(--ha-space-2, 8px) 0 var(--ha-space-4, 16px); color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); }
      .display-params-label { font-weight: var(--ha-font-weight-medium, 500); margin-bottom: var(--ha-space-1, 4px); }
      .display-params { display: flex; align-items: center; gap: var(--ha-space-2, 8px); }
      .display-params code { flex: 1; min-width: 0; overflow-wrap: anywhere; padding: 6px 8px; border-radius: var(--ha-border-radius-sm, 4px);
        background: var(--secondary-background-color); font-family: var(--ha-font-family-code, monospace); font-size: 0.9em; user-select: all; }
      .knobs { display: flex; flex-direction: column; gap: var(--ha-space-4, 16px); }
      .knobs .dlg-text { margin-bottom: var(--ha-space-2, 8px); }
      .pair { display: grid; grid-template-columns: repeat(auto-fit, minmax(100px, 1fr)); gap: var(--ha-space-2, 8px); }
      .slider .name { margin-bottom: var(--ha-space-1, 4px); }
      .slider .row { display: flex; align-items: center; gap: var(--ha-space-4, 16px); }
      .slider ha-slider { flex: 1; width: auto; }
      .slider wa-input { width: 72px; flex: none; }
    `,
  ];

  declare _data: Knobs;
  declare _picture: string;
  declare _meta: string;
  declare _problem: string;
  protected width: DialogWidth = "large";
  protected tall = true;
  item!: Item;
  private _seq = 0;
  private _timer?: ReturnType<typeof setTimeout>;
  private _objectUrl?: string;

  static create(item: Item, heading: string): ShoeboxDisplay {
    const d = document.createElement("shoebox-display");
    d.item = item;
    d.heading = heading;
    return d;
  }

  constructor() {
    super();
    this._data = initialKnobs();
    this._picture = "";
    this._meta = "";
    this._problem = "";
    this.onClose = () => {
      clearTimeout(this._timer);
      this._seq++;
      if (this._objectUrl) URL.revokeObjectURL(this._objectUrl);
    };
  }

  connectedCallback(): void {
    super.connectedCallback();
    if (!this._picture && !this._problem) void this._update();
  }

  private _set(patch: Partial<Knobs>): void {
    this._data = changeKnobs(this._data, patch);
    clearTimeout(this._timer);
    this._timer = setTimeout(() => void this._update(), DEBOUNCE_MS);
  }

  private async _update(): Promise<void> {
    const mine = ++this._seq;
    const params = deviceParams(this._data);
    const query = renderQuery(this.item.path, params);
    try {
      const signed = await this.host.hass!.callWS<{ path: string }>({ type: "auth/sign_path", path: `${RENDER_URL}?${query}`, expires: 300 });
      const response = await fetch(signed.path);
      if (mine !== this._seq) return;
      if (!response.ok) throw new Error(((await response.json().catch(() => ({}))) as { message?: string }).message || response.statusText);
      const blob = await response.blob();
      if (mine !== this._seq) return;
      if (this._objectUrl) URL.revokeObjectURL(this._objectUrl);
      this._objectUrl = URL.createObjectURL(blob);
      this._picture = this._objectUrl;
      this._problem = "";
      this._meta = this.host.t("display_file", { type: blob.type || "?", size: sizeText(blob.size), width: params.get("width") ?? "", height: params.get("height") ?? "" });
    } catch (err) {
      if (mine !== this._seq) return;
      this._problem = messageOf(err);
      this._meta = "";
    }
  }

  private async _copy(): Promise<void> {
    const text = `?${paramText(deviceParams(this._data))}`;
    try {
      await navigator.clipboard.writeText(text);
      this.host.toast(this.host.t("copied"));
    } catch {
      // no clipboard (plain http): select the text for copying by hand
      const code = this.renderRoot.querySelector("code");
      if (!code) return;
      const range = document.createRange();
      range.selectNodeContents(code);
      const root = code.getRootNode() as ShadowRoot & { getSelection?: () => Selection | null };
      const sel = root.getSelection?.() ?? window.getSelection();
      sel?.removeAllRanges();
      sel?.addRange(range);
    }
  }

  private _label(name: keyof Knobs): string {
    return this.host.t((name === "custom" ? "display_custom_label" : `display_${name}`) as Key);
  }

  private _select(name: keyof Knobs, list: [string, string][]): TemplateResult {
    return html`<wa-select class="knob" data-name=${name} label=${this._label(name)} required .value=${String(this._data[name])}
      @change=${(ev: Event) => this._set({ [name]: valueOf(ev) })}>${options(list)}</wa-select>`;
  }

  private _number(name: "width" | "height"): TemplateResult {
    return html`<wa-input class="knob" data-name=${name} type="number" min="1" max="4096" required label=${this._label(name)}
      .value=${String(this._data[name])} @change=${(ev: Event) => this._set({ [name]: this._num(ev) })}></wa-input>`;
  }

  private _num(ev: Event): number | string {
    const v = valueOf(ev);
    return v === "" ? "" : Number(v);
  }

  private _slider(name: "contrast" | "saturation" | "brightness"): TemplateResult {
    const value = Number(this._data[name]);
    return html`<div class="slider">
      <div class="name">${this._label(name)}*</div>
      <div class="row">
        <ha-slider class="knob" data-name=${name} min="0" max="3" step="0.05" .value=${value} accessible-label=${this._label(name)}
          @change=${(ev: Event) => this._set({ [name]: Number((ev.target as HTMLElement & { value: number }).value) })}></ha-slider>
        <wa-input type="number" min="0" max="3" step="0.05" .value=${String(this._data[name])} aria-label=${this._label(name)}
          @change=${(ev: Event) => this._set({ [name]: this._num(ev) })}></wa-input>
      </div>
    </div>`;
  }

  protected renderBody(): unknown {
    const t = this.host.t;
    const d = this._data;
    return html`<div class="display">
      <div class="knobs">
        <p class="dlg-text">${t("display_intro")}</p>
        ${this._select("preset", [...Object.entries(PRESETS).map(([k, v]): [string, string] => [k, v.label]), ["custom", t("display_custom")]])}
        <div class="pair">${this._number("width")} ${this._number("height")}</div>
        ${this._select("fit", [["cover", t("display_fit_cover")], ["contain", t("display_fit_contain")]])}
        ${this._select("colors", [
          ["full", t("display_colors_full")],
          ["bw", t("display_colors_bw")],
          ["gray4", t("display_colors_gray", { count: 4 })],
          ["gray16", t("display_colors_gray", { count: 16 })],
          ["spectra6", t("display_colors_spectra6")],
          ["acep7", t("display_colors_acep7")],
          ["custom", t("display_colors_custom")],
        ])}
        ${d.colors === "custom"
          ? html`<wa-input class="knob" data-name="custom" label=${this._label("custom")} .value=${d.custom}
              @input=${(ev: Event) => this._set({ custom: valueOf(ev) })}></wa-input>`
          : nothing}
        ${d.colors !== "full" ? this._select("dither", [["floyd", "Floyd–Steinberg"], ["none", t("display_dither_none")]]) : nothing}
        ${this._select("format", [["auto", t("display_format_auto")], ["jpeg", "JPEG"], ["png", "PNG"], ["bmp", "BMP"]])}
        ${this._slider("contrast")} ${this._slider("saturation")} ${this._slider("brightness")}
      </div>
      <div class="display-out">
        <div class="display-preview">
          ${this._problem
            ? alertBox("warning", this._problem)
            : this._picture
              ? html`<img alt="" src=${this._picture} />`
              : html`<wa-spinner></wa-spinner>`}
        </div>
        <div class="display-meta">${this._meta}</div>
        <div class="display-params-label">${t("display_params")}</div>
        <div class="display-params">
          <code>/api/shoebox/image/image.&lt;rotation&gt;?${paramText(deviceParams(d))}</code>
          <ha-button appearance="plain" size="s" class="display-copy" @click=${this._copy}>${t("copy")}</ha-button>
        </div>
      </div>
    </div>`;
  }
}

customElements.define("shoebox-display", ShoeboxDisplay);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-display": ShoeboxDisplay;
  }
}
