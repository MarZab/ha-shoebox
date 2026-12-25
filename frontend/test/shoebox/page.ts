// Shared by Shoebox's panel tests: looking into an element, and the panel's dialogs.

import type { LitElement } from "lit";

import type { KitPanel } from "../../src/kit/kit-panel.js";

export const $ = <T extends Element = HTMLElement>(el: LitElement, sel: string) => el.shadowRoot!.querySelector<T>(sel);
export const $$ = (el: LitElement, sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)];
export const text = (n: Element | null) => (n?.textContent ?? "").replace(/\s+/g, " ").trim();

/** The title of a dialog, given its shadow root. */
export const title = (root: ShadowRoot) => root.querySelector<HTMLElement & { headerTitle: string }>(".dialog")!.headerTitle;

/** A key as pressed with the focus on `target`. */
export function press(target: Element, key: string, shiftKey = false): void {
  target.dispatchEvent(new KeyboardEvent("keydown", { key, shiftKey, bubbles: true, composed: true, cancelable: true }));
}

/** The messages the panel shows, from now on. */
export function toasts(panel: KitPanel): string[] {
  const shown: string[] = [];
  const show = panel.showToast.bind(panel);
  panel.showToast = (toast) => {
    shown.push(toast.text);
    show(toast);
  };
  return shown;
}

/** An answer given by hand. */
export function later<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((ok) => (resolve = ok));
  return { promise, resolve };
}
