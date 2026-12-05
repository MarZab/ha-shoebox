// Shoebox's grant editor: one list of who may do what where, through `shoebox/grants` and
// `shoebox/grants/set` (websocket.py). Where is a folder's path ("local/Family/2024 Summer", as
// after /shoebox/folder/ in the address) and everything in it, or "*" for every media folder.
// Admins get every grant; someone who may change a folder, the grants of that folder and below.
// Saving sends the whole list; the server refuses a folder the user may not change.
//
// `levels` names the levels offered (Shoebox: See and Change); a grant at another level still
// shows, with the kit's name. People are person entities, voice satellites assist_satellite
// entities' devices.

import "@home-assistant/webawesome/dist/components/input/input.js";
import "@home-assistant/webawesome/dist/components/option/option.js";
import "@home-assistant/webawesome/dist/components/select/select.js";
import { css, html, LitElement, nothing, type PropertyValues, type TemplateResult } from "lit";

import "../kit/ha/button.js";
import { errorText } from "../kit/kit-panel.js";
import type { HomeAssistant } from "../kit/types.js";
import { textsFor } from "./i18n.js";


interface Option {
  value: string;
  label: string;
}

export interface GrantRow {
  who: string;
  level: string;
  /** A folder's path, or "*" for every media folder. */
  where: string;
}

export const LEVELS = ["read", "control", "edit"] as const;

export class ShoeboxGrantEditor extends LitElement {
  static properties = {
    hass: { attribute: false },
    here: { type: String },
    levels: { attribute: false },
    grants: { state: true },
    error: { state: true },
    dirty: { state: true },
    status: { state: true },
  };

  declare hass?: HomeAssistant;
  /** Where a new grant starts: the folder shown ("" at the top: every media folder). */
  declare here: string;
  /** The levels offered, by the integration's names (read, control, edit); without it all
   * three, with the kit's names. */
  declare levels?: Partial<Record<(typeof LEVELS)[number], string>>;
  declare grants?: GrantRow[];
  declare error: string;
  declare dirty: boolean;
  declare status: string;

  constructor() {
    super();
    this.here = "";
    this.error = "";
    this.dirty = false;
    this.status = "";
  }

  static styles = [
    css`
      :host {
        display: block;
      }
      /* Who, May, Where and Remove in columns, shared by the heading and every row */
      .grid {
        display: grid;
        grid-template-columns: minmax(0, 15em) minmax(0, 7em) minmax(0, 1fr) auto;
        column-gap: 8px;
      }
      .row {
        grid-column: 1 / -1;
        display: grid;
        grid-template-columns: subgrid;
        gap: 8px;
        align-items: center;
        margin: 6px 0;
      }
      /* the heading names the columns; each field keeps its label for screen readers */
      wa-select::part(form-control-label),
      wa-input::part(form-control-label) {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip-path: inset(50%);
        white-space: nowrap;
      }
      .muted {
        color: var(--secondary-text-color);
      }
      .warning {
        color: var(--warning-color);
      }
      .sr {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip-path: inset(50%);
        white-space: nowrap;
      }
      .error {
        color: var(--error-color);
      }
      .actions {
        display: flex;
        gap: 8px;
        align-items: center;
        margin-top: 12px;
      }
      .hint {
        margin: 4px 0 0;
        font-size: var(--ha-font-size-s, 12px);
      }
      /* phones: each grant on its own lines, with the fields' own labels */
      @media (max-width: 600px) {
        .row.head {
          display: none;
        }
        .row.grant {
          grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
          margin: 0;
          padding: 12px 0;
          border-bottom: 1px solid var(--divider-color);
        }
        .row.grant .where {
          grid-column: 1 / -1;
        }
        .row.grant .remove {
          justify-self: start;
        }
        wa-select::part(form-control-label),
        wa-input::part(form-control-label) {
          position: static;
          width: auto;
          height: auto;
          clip-path: none;
        }
      }
    `,
  ];

  private get t() {
    return textsFor(this.hass);
  }

  protected willUpdate(changed: PropertyValues<this>): void {
    if (changed.has("hass") && this.hass && this.grants === undefined && !this.error) void this.load();
  }

  async load(): Promise<void> {
    if (!this.hass) return;
    try {
      const result = await this.hass.callWS<{ grants: GrantRow[] }>({ type: "shoebox/grants" });
      this.grants = result.grants;
      this.dirty = false;
      this.error = "";
    } catch (err) {
      // Not an empty list: saving one would replace the grants that are there.
      this.grants = undefined;
      this.error = errorText(err);
    }
  }

  /** Every `who` the editor offers, with its label: everyone, admins, automations, people,
   * satellites. */
  subjects(): [string, string][] {
    const t = this.t;
    const states = this.hass?.states ?? {};
    const name = (id: string) => String(states[id]?.attributes.friendly_name ?? id);
    const people = Object.keys(states)
      .filter((id) => id.startsWith("person."))
      .map((id): [string, string] => [id, name(id)]);
    const satellites = Object.keys(states)
      .filter((id) => id.startsWith("assist_satellite."))
      .map((id) => [this.hass?.entities?.[id]?.device_id, name(id)] as const)
      .filter((pair): pair is readonly [string, string] => Boolean(pair[0]))
      .map(([device, label]): [string, string] => [`device:${device}`, t("grant_satellite", { name: label })]);
    const byLabel = (a: [string, string], b: [string, string]) => a[1].localeCompare(b[1]);
    return [
      ["everyone", t("grant_everyone")],
      ["admins", t("grant_admins")],
      ["automations", t("grant_automations")],
      ...people.sort(byLabel),
      ...satellites.sort(byLabel),
    ];
  }

  private label(who: string, subjects: [string, string][]): string {
    return subjects.find(([id]) => id === who)?.[1] ?? this.t("grant_unknown", { who });
  }

  /** A row's choices: everyone the editor offers, and the row's own when it is not one of them. */
  private whoOptions(who: string, subjects: [string, string][]): Option[] {
    const own = subjects.some(([id]) => id === who) ? [] : [{ value: who, label: this.label(who, subjects) }];
    return [...own, ...subjects.map(([value, label]) => ({ value, label }))];
  }

  private levelName(level: string): string {
    return this.levels?.[level as (typeof LEVELS)[number]] ?? this.t(`grant_${level}` as "grant_read");
  }

  /** The levels offered: those `levels` names (all three without it, or when it names none). */
  offered(): string[] {
    const named = LEVELS.filter((level) => this.levels?.[level] !== undefined);
    return named.length ? named : [...LEVELS];
  }

  /** A row's level choices: the offered ones, and its own when that is not one of them. */
  private levelOptions(level: string): Option[] {
    const offered = this.offered();
    const values: string[] = LEVELS.filter((l) => l === level || offered.includes(l));
    if (!values.includes(level)) values.push(level); // not a level of the kit's: shown as it is
    return values.map((value) => ({ value, label: this.levelName(value) }));
  }

  private changeRow(index: number, patch: Partial<GrantRow>): void {
    this.grants = (this.grants ?? []).map((row, i) => (i === index ? { ...row, ...patch } : row));
    this.dirty = true;
    this.status = "";
  }

  private removeRow(index: number): void {
    this.grants = (this.grants ?? []).filter((_, i) => i !== index);
    this.dirty = true;
    this.status = "";
  }

  private addRow(): void {
    const where = this.here || "*";
    this.grants = [...(this.grants ?? []), { who: "everyone", level: this.offered()[0], where }];
    this.dirty = true;
    this.status = "";
  }

  async save(): Promise<void> {
    if (!this.hass || !this.grants) return;
    try {
      await this.hass.callWS({ type: "shoebox/grants/set", grants: this.grants });
      this.dirty = false;
      this.error = "";
      this.status = this.t("grant_saved");
      this.dispatchEvent(new CustomEvent("grants-changed", { bubbles: true, composed: true }));
    } catch (err) {
      this.error = errorText(err);
    }
  }

  render() {
    const t = this.t;
    if (this.grants === undefined) {
      return this.error
        ? html`<p class="error" role="alert">${this.error}</p>
            <ha-button class="retry" appearance="plain" @click=${() => void this.load()}>
              ${t("grant_retry")}
            </ha-button>`
        : nothing;
    }
    const subjects = this.subjects();
    const choose = (label: string, cls: string, value: string, options: Option[],
      onChange: (value: string) => void) => html`<wa-select
        class=${cls}
        label=${label}
        size="small"
        .value=${value}
        @change=${(e: Event) => onChange((e.target as HTMLElement & { value: string }).value)}
      >
        ${options.map((o) => html`<wa-option value=${o.value}>${o.label}</wa-option>`)}
      </wa-select>`;
    return html`
      ${this.grants.length ? nothing : html`<p class="muted">${t("grant_none")}</p>`}
      <div class="grid">
      <div class="row head muted">
        <span>${t("grant_who")}</span><span>${t("grant_level")}</span><span>${t("grant_where")}</span>
      </div>
      ${this.grants.map(
        (row, index) => html`
          <div class="row grant">
            ${choose(t("grant_who"), "who", row.who, this.whoOptions(row.who, subjects), (who) =>
              this.changeRow(index, { who }),
            )}
            ${choose(t("grant_level"), "level", row.level, this.levelOptions(row.level), (level) =>
              this.changeRow(index, { level }),
            )}
            <wa-input
              class="where"
              label=${t("grant_where")}
              size="small"
              .value=${row.where}
              @input=${(e: Event) =>
                this.changeRow(index, { where: (e.target as HTMLInputElement).value ?? "" })}
            ></wa-input>
            <ha-button class="remove" variant="danger" appearance="plain" @click=${() => this.removeRow(index)}>
              ${t("grant_remove")}<span class="sr">: ${this.label(row.who, subjects)}</span>
            </ha-button>
          </div>
        `,
      )}
      </div>
      <p class="muted hint">${t("grant_where_hint")}</p>
      ${this.grants.some((row) => row.who === "everyone")
        ? html`<p class="warning" role="note">${t("grant_everyone_warning")}</p>`
        : nothing}
      ${this.error ? html`<p class="error" role="alert">${this.error}</p>` : nothing}
      <div class="actions">
        <ha-button class="add" appearance="plain" @click=${() => this.addRow()}>
          ${t("grant_add")}
        </ha-button>
        <ha-button class="save" ?disabled=${!this.dirty} @click=${() => void this.save()}>
          ${t("grant_save")}
        </ha-button>
        <span class="muted" role="status">${this.status}</span>
      </div>
    `;
  }
}

customElements.define("shoebox-grant-editor", ShoeboxGrantEditor);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-grant-editor": ShoeboxGrantEditor;
  }
}

export interface GrantEditorProps {
  hass: HomeAssistant | undefined;
  /** The folder shown: where a new grant starts. */
  here: string;
  /** What each level means here, in the user's language. */
  levels?: Partial<Record<(typeof LEVELS)[number], string>>;
  /** The grants were saved. */
  onChange?: () => void;
}

/** The grant editor (shown to admins and whoever may change the folder shown). */
export function GrantEditor(props: GrantEditorProps): TemplateResult {
  return html`<shoebox-grant-editor
    class="grant-editor"
    .hass=${props.hass}
    .here=${props.here}
    .levels=${props.levels}
    @grants-changed=${() => props.onChange?.()}
  ></shoebox-grant-editor>`;
}
