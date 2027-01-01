// "Who may see and change": one list of who may do what where (grant-editor.ts), as far as the
// user may change it; a new grant starts at the folder shown. The server checks every request
// (custom_components/shoebox/grants.py).

import { css, type CSSResultGroup, html } from "lit";

import { GrantEditor } from "./grant-editor.js";
import { type DialogWidth, ShoeboxDialog } from "./dialog.js";
import type { Host } from "./common.js";
import type { T } from "./i18n.js";

/** The grant editor's levels in Shoebox's words: See and Change only (the kit's control gives
 * nothing more than see here, grants.py). */
export const levelNames = (t: T) => ({ read: t("level_see"), edit: t("level_change") });

export class ShoeboxSharing extends ShoeboxDialog {
  static styles: CSSResultGroup = [
    ShoeboxDialog.styles,
    css`
      .hint { margin: 0 0 var(--ha-space-4, 16px); color: var(--secondary-text-color); }
    `,
  ];

  protected width: DialogWidth = "large";
  protected get guarded(): boolean {
    return true;
  }
  here = "";

  /** `here`: the folder shown ("" at the top). */
  static create(here: string, host: Host): ShoeboxSharing {
    const d = document.createElement("shoebox-sharing");
    d.heading = host.t("sharing");
    d.here = here;
    return d;
  }

  protected renderBody(): unknown {
    const t = this.host.t;
    return html`<p class="hint">${t("sharing_hint")}</p>
      ${GrantEditor({
        hass: this.host.hass,
        here: this.here,
        levels: levelNames(t),
        onChange: () => void this.host.reload(),
      })}`;
  }
}

customElements.define("shoebox-sharing", ShoeboxSharing);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-sharing": ShoeboxSharing;
  }
}
