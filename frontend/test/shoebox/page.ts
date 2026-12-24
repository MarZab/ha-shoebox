// Shared by Shoebox's panel tests: looking into an element, and the panel's dialogs.

import type { LitElement } from "lit";

export const $ = <T extends Element = HTMLElement>(el: LitElement, sel: string) => el.shadowRoot!.querySelector<T>(sel);
export const $$ = (el: LitElement, sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)];
export const text = (n: Element | null) => (n?.textContent ?? "").replace(/\s+/g, " ").trim();

/** A key as pressed with the focus on `target`. */
export function press(target: Element, key: string, shiftKey = false): void {
  target.dispatchEvent(new KeyboardEvent("keydown", { key, shiftKey, bubbles: true, composed: true, cancelable: true }));
}

/** The notifications the panel asks Home Assistant to show, from now on. */
export function toasts(panel: LitElement): string[] {
  const shown: string[] = [];
  panel.addEventListener("hass-notification", (ev) => shown.push((ev as CustomEvent<{ message: string }>).detail.message));
  return shown;
}

/** An answer given by hand. */
export function later<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((ok) => (resolve = ok));
  return { promise, resolve };
}
