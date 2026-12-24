// The panel's dialogs on Web Awesome's <wa-dialog>, in Home Assistant's dialog look: the base
// class (ShoeboxDialog: opens itself when added, removes itself when closed, a primary button that
// shows its error in the dialog and stays open on failure) and the small ones: a name (new folder,
// rename), a delete confirmation and Move. The panel opens them (shoebox-panel.ts, openDialog()).

import "@home-assistant/webawesome/dist/components/dialog/dialog.js";
import WaInput from "@home-assistant/webawesome/dist/components/input/input.js";
import { mdiClose, mdiFolderHomeOutline, mdiFolderOutline } from "@mdi/js";
import { css, type CSSResultGroup, html, LitElement, nothing, type PropertyValues, type TemplateResult } from "lit";

import { alertBox, commonStyles, type Field, type Host, iconButton, messageOf, valueOf } from "./common.js";
import { setModalOpen } from "../kit/index.js";
import { type Item, moveAllowed } from "./files.js";

export type DialogWidth = "small" | "medium" | "large";

/** A focused text field: Enter there is the primary button, arrow keys stay in it. */
export const inField = (ev: Event): boolean => ev.composedPath().some((n) => n instanceof WaInput);

export const dialogStyles = css`
  wa-dialog {
    --width: 580px;
    --spacing: var(--ha-space-6, 24px);
    --wa-color-overlay-modal: var(--ha-dialog-scrim-color, rgba(0, 0, 0, 0.32));
  }
  wa-dialog.small { --width: 320px; }
  wa-dialog.large { --width: 1024px; }
  wa-dialog::part(dialog) {
    background: var(--ha-dialog-surface-background, var(--card-background-color, #fff));
    color: var(--primary-text-color);
    border-radius: var(--ha-dialog-border-radius, 24px);
    max-width: calc(100vw - 32px);
    max-height: calc(100vh - 32px);
  }
  /* Home Assistant's dialog header: close (x) before the title */
  wa-dialog::part(header) { padding-inline-start: var(--ha-space-3, 12px); padding-block-start: var(--ha-space-3, 12px); }
  wa-dialog::part(title) { min-width: 0; font-size: var(--ha-font-size-xl, 20px); font-weight: var(--ha-font-weight-medium, 500); }
  wa-dialog::part(header-actions) { align-items: center; }
  wa-dialog::part(close-button) { display: none; }
  .dlg-title { display: flex; align-items: center; min-width: 0; }
  .dlg-title span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  wa-dialog::part(body) { padding-top: var(--ha-space-4, 16px); }
  .dlg-text { margin: 0; color: var(--primary-text-color); }
  .buttons { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--ha-space-2, 8px); }
`;

export abstract class ShoeboxDialog extends LitElement {
  static properties = {
    host: { attribute: false },
    heading: { state: true },
    _error: { state: true },
    _busy: { state: true },
  };

  static styles: CSSResultGroup = [commonStyles, dialogStyles];

  declare host: Host;
  declare heading: string;
  declare _error: string;
  declare _busy: boolean;
  /** Called once the dialog closed and left the page. */
  onClose?: () => void;
  protected width: DialogWidth = "medium";
  /** The primary button's text; none: no footer of the base's. */
  protected primaryText = "";
  protected danger = false;

  constructor() {
    super();
    this.heading = "";
    this._error = "";
    this._busy = false;
  }

  get dialog(): (HTMLElement & { open: boolean }) | null {
    return this.renderRoot.querySelector("wa-dialog");
  }

  /** The primary button's work: false keeps the dialog open, an error is shown in it. */
  protected primary(): Promise<boolean | void> | boolean | void {}

  protected abstract renderBody(): unknown;

  protected renderHeaderActions(): unknown {
    return nothing;
  }

  protected renderFooter(): unknown {
    if (!this.primaryText) return nothing;
    return html`<div slot="footer" class="buttons">
      <ha-button appearance="plain" data-dlg="cancel" @click=${this.close}>${this.host.t("cancel")}</ha-button>
      <ha-button data-dlg="ok" variant=${this.danger ? "danger" : "brand"} ?loading=${this._busy} @click=${this.submit}
        >${this.primaryText}</ha-button
      >
    </div>`;
  }

  protected firstUpdated(changed: PropertyValues): void {
    super.firstUpdated(changed);
    // opened after the first frame, so it shows with Home Assistant's animation
    requestAnimationFrame(() => {
      const d = this.dialog;
      if (d) {
        setModalOpen(d, true);
        d.open = true;
      }
    });
  }

  close = (): void => {
    const d = this.dialog;
    if (d?.open) d.open = false;
    else this._gone();
  };

  submit = async (): Promise<void> => {
    if (this._busy) return;
    this._error = "";
    this._busy = true;
    try {
      if ((await this.primary()) !== false) this.close();
    } catch (err) {
      this._error = messageOf(err);
    } finally {
      this._busy = false;
    }
  };

  disconnectedCallback(): void {
    super.disconnectedCallback();
    if (this.dialog) setModalOpen(this.dialog, false);
  }

  private _gone(): void {
    if (!this.isConnected) return;
    this.remove();
    this.onClose?.();
  }

  private _afterHide = (ev: Event): void => {
    // menus and tooltips inside send their own wa-after-hide
    if (ev.target === this.dialog) this._gone();
  };

  private _enter = (ev: KeyboardEvent): void => {
    if (ev.key === "Enter" && this.primaryText && inField(ev)) {
      ev.preventDefault();
      void this.submit();
    }
  };

  render(): TemplateResult {
    return html`<wa-dialog class=${this.width} label=${this.heading} @wa-after-hide=${this._afterHide} @keydown=${this._enter}>
      <div slot="label" class="dlg-title">
        ${iconButton({ path: mdiClose, label: this.host.t("close"), class: "dlg-close", onClick: this.close })}<span>${this.heading}</span>
      </div>
      ${this.renderHeaderActions()}
      ${this._error ? html`<div class="dlg-error">${alertBox("danger", this._error)}</div>` : nothing}
      ${this.renderBody()} ${this.renderFooter()}
    </wa-dialog>`;
  }
}

/** A name: a new folder, or a rename (the name before the extension selected). */
export class ShoeboxPrompt extends ShoeboxDialog {
  protected width: DialogWidth = "small";
  label = "";
  value = "";
  selectStem = false;
  onValue: (value: string) => Promise<void> = async () => {};

  static create(o: { heading: string; label: string; value: string; primary: string; onValue: (v: string) => Promise<void>; selectStem?: boolean }): ShoeboxPrompt {
    const d = document.createElement("shoebox-prompt");
    d.heading = o.heading;
    d.label = o.label;
    d.value = o.value;
    d.primaryText = o.primary;
    d.onValue = o.onValue;
    d.selectStem = o.selectStem ?? false;
    return d;
  }

  protected async primary(): Promise<boolean> {
    const v = String(this.renderRoot.querySelector<Field>("#value")?.value ?? "").trim();
    if (!v) return false;
    await this.onValue(v);
    return true;
  }

  private _shown = (ev: Event): void => {
    if (ev.target !== this.dialog || !this.selectStem || !this.value.includes(".")) return;
    const input = this.renderRoot.querySelector<Field & { setSelectionRange(a: number, b: number): void }>("#value");
    input?.setSelectionRange(0, this.value.lastIndexOf("."));
  };

  protected renderBody(): unknown {
    return html`<wa-input id="value" autofocus label=${this.label} .value=${this.value}></wa-input>`;
  }

  protected firstUpdated(changed: PropertyValues): void {
    super.firstUpdated(changed);
    this.dialog?.addEventListener("wa-after-show", this._shown);
  }
}

/** Delete a file or a folder: asks first; deleted only with the red button. */
export class ShoeboxConfirm extends ShoeboxDialog {
  protected width: DialogWidth = "small";
  protected danger = true;
  text = "";
  onConfirm: () => Promise<void> = async () => {};

  static create(o: { heading: string; text: string; primary: string; onConfirm: () => Promise<void> }): ShoeboxConfirm {
    const d = document.createElement("shoebox-confirm");
    d.heading = o.heading;
    d.text = o.text;
    d.primaryText = o.primary;
    d.onConfirm = o.onConfirm;
    return d;
  }

  protected async primary(): Promise<boolean> {
    await this.onConfirm();
    return true;
  }

  protected renderBody(): unknown {
    return html`<p class="dlg-text" role="alert">${this.text}</p>`;
  }
}

/** Move to a folder: every folder, filtered by a search; not where it is, not into itself. */
export class ShoeboxMove extends ShoeboxDialog {
  static properties = { ...ShoeboxDialog.properties, _filter: { state: true }, _selected: { state: true } };
  static styles: CSSResultGroup = [
    ShoeboxDialog.styles,
    css`
      .folders { max-height: 50vh; overflow: auto; margin-top: var(--ha-space-2, 8px); }
      .folder-row { display: flex; align-items: center; gap: 12px; padding: 10px 12px; border-radius: var(--ha-border-radius-md, 8px); cursor: pointer; }
      .folder-row:hover { background: var(--secondary-background-color); }
      .folder-row:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
      .folder-row.sel { background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.15); color: var(--primary-color); }
      .folder-row[disabled] { opacity: 0.4; pointer-events: none; }
      .folder-row wa-icon { font-size: 24px; }
    `,
  ];

  declare _filter: string;
  declare _selected: string | null;
  item!: Item;
  folders: string[] = [];
  done?: (to: string) => void;

  constructor() {
    super();
    this._filter = "";
    this._selected = null;
  }

  static create(item: Item, folders: string[], host: Host, after?: (to: string) => void): ShoeboxMove {
    const d = document.createElement("shoebox-move");
    d.heading = host.t("move_title", { name: item.name });
    d.primaryText = host.t("move_to");
    d.item = item;
    d.folders = folders; // the top level only lists the media folders: nothing can go there
    d.done = after;
    return d;
  }

  protected async primary(): Promise<boolean> {
    const to = this._selected;
    if (to === null) throw new Error(this.host.t("choose_folder"));
    await this.host.action("move", { path: this.item.path, to });
    await this.host.reload();
    this.done?.(to ? `${to}/${this.item.name}` : this.item.name);
    return true;
  }

  private _key(ev: KeyboardEvent, f: string): void {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      ev.stopPropagation();
      this._selected = f;
    }
  }

  protected renderBody(): unknown {
    const filter = this._filter.toLowerCase();
    const rows = this.folders.filter((f) => !filter || this.host.shown(f).toLowerCase().includes(filter));
    return html`<wa-input with-clear label=${this.host.t("filter_folders")} id="filter"
        @input=${(ev: Event) => (this._filter = valueOf(ev))}></wa-input>
      <div class="folders" role="listbox">
        ${rows.map((f) => {
          const off = !moveAllowed(this.item, f);
          const sel = f === this._selected;
          return html`<div class="folder-row ${sel ? "sel" : ""}" data-f=${f} ?disabled=${off} tabindex=${off ? nothing : "0"}
            role=${off ? nothing : "option"} aria-selected=${String(sel)}
            @click=${() => (this._selected = f)} @keydown=${(ev: KeyboardEvent) => this._key(ev, f)}>
            <wa-icon .path=${f.includes("/") ? mdiFolderOutline : mdiFolderHomeOutline}></wa-icon><span>${this.host.shown(f)}</span>
          </div>`;
        })}
      </div>`;
  }
}

customElements.define("shoebox-prompt", ShoeboxPrompt);
customElements.define("shoebox-confirm", ShoeboxConfirm);
customElements.define("shoebox-move", ShoeboxMove);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-prompt": ShoeboxPrompt;
    "shoebox-confirm": ShoeboxConfirm;
    "shoebox-move": ShoeboxMove;
  }
}
