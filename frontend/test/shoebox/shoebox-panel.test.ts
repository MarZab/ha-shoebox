// <shoebox-panel> (src/shoebox-panel.ts): listing, the address, search and the delete
// confirmation, against a fake Home Assistant.

import type { LitElement } from "lit";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import "../../src/shoebox-panel.js";
import type { ShoeboxPanel } from "../../src/shoebox-panel.js";
import type { Item } from "../../src/shoebox/files.js";
import type { WsMessage } from "../../src/kit/types.js";
import { fakeHass, type FakeHass, mount, settle } from "../kit/fake-hass.js";

const TITLES = { local: "media" };
const FOLDER: Item[] = [
  { path: "local/Family", name: "Family", type: "folder", modified: 1_700_000_000 },
  { path: "local/beach.jpg", name: "beach.jpg", type: "image", size: 2048, thumb: "/api/shoebox/render?x=1" },
  { path: "local/notes.txt", name: "notes.txt", type: "file", size: 10 },
];

let hass: FakeHass;
let services: WsMessage[];

beforeEach(() => {
  localStorage.clear();
  history.replaceState(null, "", "/shoebox");
});
afterEach(() => document.body.replaceChildren());

async function panel(path = "", handlers: Record<string, (msg: WsMessage) => unknown> = {}): Promise<ShoeboxPanel> {
  services = [];
  hass = fakeHass({
    "shoebox/browse": (msg) => ({ items: msg.path === "local" ? FOLDER : [], titles: TITLES, path: msg.path }),
    "shoebox/search": () => ({ items: [FOLDER[1]], titles: TITLES, more: false }),
    call_service: (msg) => {
      services.push(msg);
      return { response: null };
    },
    ...handlers,
  });
  const el = await mount<ShoeboxPanel>("shoebox-panel", { hass, route: { prefix: "/shoebox", path } });
  await settle(el);
  await settle(el);
  return el;
}

const $ = <T extends Element = HTMLElement>(el: LitElement, sel: string) => el.shadowRoot!.querySelector<T>(sel);
const $$ = (el: LitElement, sel: string) => [...el.shadowRoot!.querySelectorAll<HTMLElement>(sel)];
const text = (n: Element | null) => (n?.textContent ?? "").replace(/\s+/g, " ").trim();
const browsed = () => hass.calls.filter((c) => c.type === "shoebox/browse").map((c) => c.path);

/** Picks an entry of a tile's ⋮ menu (the menu's wa-select event). */
function pick(el: LitElement, name: string, value: string): void {
  const menu = $(el, `.tile[aria-label="${name}"] .item-menu`)!;
  menu.dispatchEvent(new CustomEvent("wa-select", { detail: { item: { value } }, bubbles: true }));
}

/** An open dialog's shadow root. */
const dialog = (el: LitElement, tag: string) => ($(el, `#dialogs ${tag}`) as LitElement | null)?.shadowRoot ?? null;

describe("shoebox-panel", () => {
  it("opens the only media folder at the top, as Home Assistant's media browser does", async () => {
    const el = await panel();
    expect(browsed()).toEqual(["", "local"]);
    expect(text($(el, ".crumbs .here"))).toBe("Media");
    expect(text($(el, ".count"))).toBe("3 items");
    expect($$(el, ".tile").map((t) => t.getAttribute("aria-label"))).toEqual(["Family", "beach.jpg", "notes.txt"]);
    // a picture: the grid (auto); a folder can take dropped files
    expect($(el, ".content .grid")).not.toBeNull();
    expect($(el, '.tile[aria-label="Family"]')!.dataset.folder).toBe("local/Family");
    expect($(el, '[data-v="upload"]')).not.toBeNull();
  });

  it("follows the address into a folder and draws the path", async () => {
    const el = await panel("/folder/local/Family");
    expect(browsed()).toEqual(["local/Family"]);
    expect(text($(el, ".crumbs"))).toContain("Media");
    expect(text($(el, ".crumbs .here"))).toBe("Family");
    expect(text($(el, ".empty"))).toBe("This folder is empty. Drop pictures here or use Upload.");
  });

  it("remembers the view chosen in the menu", async () => {
    const el = await panel();
    $(el, "#settings-menu")!.dispatchEvent(new CustomEvent("wa-select", { detail: { item: { value: "view-list" } } }));
    await settle(el);
    expect($(el, ".content .list")).not.toBeNull();
    expect(localStorage.getItem("shoebox-view")).toBe("list");
  });

  it("searches this folder and below, and shows where each result is", async () => {
    const el = await panel();
    $(el, "#settings-menu")!.dispatchEvent(new CustomEvent("wa-select", { detail: { item: { value: "search" } } }));
    await settle(el);
    const input = $<HTMLElement & { value: string }>(el, "#search-input")!;
    input.value = " beach ";
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" }));
    await settle(el);
    expect(hass.calls.at(-1)).toEqual({ type: "shoebox/search", path: "local", query: "beach" });
    expect(text($(el, ".count"))).toBe("1 result");
    expect(text($(el, ".tile .sub"))).toBe("Media");
  });

  it("deletes only after the confirmation, then lists the folder again", async () => {
    const el = await panel();
    pick(el, "beach.jpg", "delete");
    await settle(el);
    const confirm = dialog(el, "shoebox-confirm")!;
    expect(text(confirm.querySelector(".dlg-title"))).toBe("Delete beach.jpg?");
    expect(text(confirm.querySelector(".dlg-text"))).toBe("The file is deleted from the media folder. This cannot be undone.");
    expect(services).toEqual([]);

    const before = browsed().length;
    confirm.querySelector<HTMLElement>('[data-dlg="ok"]')!.click();
    await settle(el);
    expect(services).toEqual([
      { type: "call_service", domain: "shoebox", service: "delete", service_data: { path: "local/beach.jpg" }, return_response: true },
    ]);
    expect(browsed().length).toBe(before + 1);
  });

  it("keeps the confirmation open with the error when the delete fails", async () => {
    const el = await panel("", {
      call_service: () => {
        throw { code: "home_assistant_error", message: "Not allowed" };
      },
    });
    pick(el, "Family", "delete");
    await settle(el);
    const confirm = dialog(el, "shoebox-confirm")!;
    expect(text(confirm.querySelector(".dlg-text"))).toBe("The folder and everything in it are deleted. This cannot be undone.");
    confirm.querySelector<HTMLElement>('[data-dlg="ok"]')!.click();
    await settle(el);
    expect(text(dialog(el, "shoebox-confirm")!.querySelector(".dlg-error"))).toBe("Not allowed");
  });

  it("shows a listing that fails, with the way back to the top", async () => {
    const el = await panel("/folder/local/Gone", {
      "shoebox/browse": () => {
        throw { code: "not_found", message: "No such folder" };
      },
    });
    expect(text($(el, "wa-callout"))).toBe("No such folder");
    expect(text($(el, ".crumbs a"))).toBe("Media");
    expect($(el, '[data-v="upload"]')).toBeNull();
  });
});
