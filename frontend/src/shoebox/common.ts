// Shared by the Shoebox panel (shoebox-panel.ts) and its dialogs: the elements they use, small
// template helpers, the shared style and what a dialog may ask of the panel (Host).

import "@home-assistant/webawesome/dist/components/callout/callout.js";
import "@home-assistant/webawesome/dist/components/divider/divider.js";
import "@home-assistant/webawesome/dist/components/icon/icon.js";
import "@home-assistant/webawesome/dist/components/input/input.js";
import "@home-assistant/webawesome/dist/components/spinner/spinner.js";
import { mdiAlertCircleOutline, mdiAlertOutline, mdiInformationOutline } from "@mdi/js";
import { css, html, nothing, type TemplateResult } from "lit";

import "../kit/ha/button.js";
import "../kit/ha/dropdown.js";
import "../kit/ha/dropdown-item.js";
import { errorText } from "../kit/index.js";
import type { HomeAssistant } from "../kit/types.js";
import type { ShoeboxDialog } from "./dialog.js";
import type { Item } from "./files.js";
import type { T } from "./i18n.js";

/** What the panel uses of Home Assistant's frontend object beyond the kit's types. */
export type Hass = HomeAssistant & {
  auth?: {
    expired?: boolean;
    accessToken?: string;
    data?: { access_token?: string };
    refreshAccessToken?: () => Promise<void>;
  };
  fetchWithAuth?: (url: string, init?: RequestInit) => Promise<Response>;
};

/** What a dialog asks of the panel. */
export interface Host {
  hass?: Hass;
  t: T;
  lang: string;
  /** The listed items (the viewer goes to the previous and next picture among them). */
  items: Item[];
  ws<R>(type: string, data?: Record<string, unknown>): Promise<R>;
  /** A shoebox action with its response. */
  action<R>(service: string, data: Record<string, unknown>): Promise<R | undefined>;
  /** A path as Home Assistant's media browser names it. */
  shown(path: string): string;
  reload(): Promise<void>;
  /** A picture changed: list the folder again for new thumbnails. */
  refreshThumb(): void;
  toast(message: string): void;
  /** An error as a notification. */
  fail(err: unknown): void;
  download(item: Item): Promise<void>;
  /** Open another dialog (sets its host and shows it). */
  openDialog(dialog: ShoeboxDialog): void;
  rename(item: Item, after?: (path?: string) => void): void;
  move(item: Item, after?: (to: string) => void): Promise<void>;
  confirmDelete(item: Item, after?: () => void): void;
  openDisplay(item: Item): void;
}

/** A Web Awesome field (wa-input, wa-select): its value (null while empty). */
export type Field = HTMLElement & { value: string | null; updateComplete: Promise<boolean> };

/** The value of the field an input or change event came from ("" while empty). */
export const valueOf = (ev: Event): string => (ev.target as Field).value ?? "";

/** An error's text: Home Assistant's message, also from an HTTP answer's body. */
export const messageOf = (err: unknown): string => {
  const e = err as { message?: string; body?: { message?: string } } | null;
  return e?.message || e?.body?.message || errorText(err);
};

export interface IconButtonOptions {
  path: string;
  /** What it does: its tooltip, and its name for screen readers. */
  label: string;
  onClick?: (ev: MouseEvent) => void;
  class?: string;
  slot?: string;
  disabled?: boolean;
  /** data-v, for the dialogs' buttons. */
  v?: string;
}

/** An icon-only button: Home Assistant's button, plain and round (class iconbtn), as
 * ha-icon-button was. */
export function iconButton(o: IconButtonOptions): TemplateResult {
  return html`<ha-button
    class="iconbtn ${o.class ?? ""}"
    appearance="plain"
    variant="neutral"
    slot=${o.slot ?? nothing}
    title=${o.label}
    data-v=${o.v ?? nothing}
    ?disabled=${o.disabled ?? false}
    @click=${o.onClick}
    ><wa-icon .path=${o.path} label=${o.label}></wa-icon
  ></ha-button>`;
}

/** A menu entry: an icon and a text, value for the menu's wa-select event. */
export const menuItem = (value: string, path: string, text: string, danger = false): TemplateResult =>
  html`<ha-dropdown-item value=${value} variant=${danger ? "danger" : nothing}
    ><wa-icon slot="icon" .path=${path}></wa-icon>${text}</ha-dropdown-item
  >`;

const ALERT_ICONS = { danger: mdiAlertCircleOutline, warning: mdiAlertOutline, brand: mdiInformationOutline };

/** An alert box, as ha-alert was: error (danger), warning or info (brand). */
export const alertBox = (variant: "danger" | "warning" | "brand", text: string): TemplateResult =>
  html`<wa-callout variant=${variant} appearance="filled"
    ><wa-icon slot="icon" .path=${ALERT_ICONS[variant]}></wa-icon>${text}</wa-callout
  >`;

export const spinner = (): TemplateResult => html`<div class="center"><wa-spinner></wa-spinner></div>`;

/** The selected value of a ha-dropdown's wa-select event. */
export const selected = (ev: Event): string =>
  String((ev as CustomEvent<{ item?: { value?: string } }>).detail?.item?.value ?? "");

/** The panel's and the dialogs' common style. */
export const commonStyles = css`
  [hidden] { display: none !important; }
  .center { display: flex; justify-content: center; padding: var(--ha-space-8, 32px); }
  wa-spinner { font-size: 40px; --indicator-color: var(--primary-color); --track-color: var(--divider-color); }
  wa-callout { margin-bottom: var(--ha-space-2, 8px); }
  wa-input { display: block; }
  ha-dropdown-item.on { color: var(--primary-color); }
  ha-dropdown-item wa-icon[slot="icon"] { font-size: 24px; }
  ha-button > wa-icon[slot="start"], ha-button > wa-icon[slot="end"] { font-size: 20px; }
  /* icon buttons (iconButton()): round, the size of Home Assistant's icon buttons */
  .iconbtn { --ha-button-height: var(--icon-button-size, 48px); flex: none; color: var(--primary-text-color); }
  .iconbtn::part(base) { width: var(--icon-button-size, 48px); padding: 0; border-radius: 50%; color: inherit; }
  .iconbtn::part(label) { display: flex; }
  .iconbtn > wa-icon { font-size: var(--icon-size, 24px); }
  .iconbtn[disabled] { color: var(--disabled-text-color, rgba(0, 0, 0, 0.38)); }
`;
