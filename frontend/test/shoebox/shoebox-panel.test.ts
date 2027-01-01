// <shoebox-panel> (src/shoebox-panel.ts): listing, the address, search and the delete
// confirmation, reconnecting, against a fake Home Assistant.

import type { LitElement } from "lit";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../../src/shoebox-panel.js";
import type { ShoeboxPanel } from "../../src/shoebox-panel.js";
import type { Item } from "../../src/shoebox/files.js";
import type { WsMessage } from "../../src/kit/types.js";
import { fakeHass, type FakeHass, mount, settle } from "../kit/fake-hass.js";
import { $, $$, text, title } from "./page.js";

const TITLES = { local: "media" };
const FOLDER: Item[] = [
  { path: "local/Family", name: "Family", type: "folder", modified: 1_700_000_000, write: true },
  { path: "local/beach.jpg", name: "beach.jpg", type: "image", size: 2048, thumb: "/api/shoebox/render?x=1", write: true },
  { path: "local/notes.txt", name: "notes.txt", type: "file", size: 10, write: true },
];
/** The same folder for someone who may only see it. */
const READ_ONLY: Item[] = FOLDER.map((item) => ({ ...item, write: false }));

let hass: FakeHass;
let services: WsMessage[];

beforeEach(() => {
  localStorage.clear();
  history.replaceState(null, "", "/shoebox");
});
afterEach(() => document.body.replaceChildren());

async function panel(
  path = "",
  handlers: Record<string, (msg: WsMessage) => unknown> = {},
  extra: Parameters<typeof fakeHass>[1] = {},
): Promise<ShoeboxPanel> {
  services = [];
  hass = fakeHass({
    "shoebox/browse": (msg) => ({ items: msg.path === "local" ? FOLDER : [], titles: TITLES, path: msg.path, write: true, sharing: [] }),
    "shoebox/search": () => ({ items: [FOLDER[1]], titles: TITLES, more: false }),
    call_service: (msg) => {
      services.push(msg);
      return { response: null };
    },
    ...handlers,
  }, extra);
  const el = await mount<ShoeboxPanel>("shoebox-panel", { hass, route: { prefix: "/shoebox", path } });
  await settle(el);
  await settle(el);
  return el;
}

const browsed = () => hass.calls.filter((c) => c.type === "shoebox/browse").map((c) => c.path);

/** The values of a tile's ⋮ menu. */
const menu = (el: LitElement, name: string) =>
  $$(el, `.tile[aria-label="${name}"] .item-menu ha-dropdown-item`).map((i) => i.getAttribute("value"));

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

  it("asks in a sheet on a phone, and gives a file the whole screen", async () => {
    const el = await panel();
    pick(el, "beach.jpg", "rename");
    await settle(el);
    expect(dialog(el, "shoebox-prompt")!.querySelector("ha-adaptive-dialog.dialog")).not.toBeNull();
    $(el, '.tile[aria-label="notes.txt"]')!.click();
    await settle(el);
    expect(dialog(el, "shoebox-file")!.querySelector("ha-dialog.dialog")).not.toBeNull();
  });

  it("deletes only after the confirmation, then lists the folder again", async () => {
    const el = await panel();
    pick(el, "beach.jpg", "delete");
    await settle(el);
    const confirm = dialog(el, "shoebox-confirm")!;
    expect(title(confirm)).toBe("Delete beach.jpg?");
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

  it("offers no changes in a folder the user may only see", async () => {
    const el = await panel("", {
      "shoebox/browse": (msg) => ({ items: msg.path === "local" ? READ_ONLY : [], titles: TITLES, path: msg.path, write: false, sharing: [] }),
    });
    expect($(el, '[data-v="upload"]')).toBeNull();
    expect($(el, '[data-v="new-folder"]')).toBeNull();
    expect($(el, '[data-v="sharing"]')).toBeNull();
    expect(menu(el, "beach.jpg")).toEqual(["open", "display", "download"]);
    expect(text($(el, ".tile")?.closest(".grid") ?? null)).toContain("Family");
  });

  it("tells a user with nothing shared, and hides the settings from non-admins", async () => {
    const el = await panel(
      "",
      { "shoebox/browse": () => ({ items: [], titles: {}, path: "", write: false, sharing: [] }) },
      { user: { id: "u2", name: "Kid", is_admin: false, is_owner: false } },
    );
    expect(text($(el, ".empty"))).toBe("Nothing is shared with you here yet. Ask an admin to share a folder with you.");
    expect($(el, '#settings-menu ha-dropdown-item[value="settings"]')).toBeNull();
  });

  it("shows who may see and change, one list starting at the folder shown", async () => {
    const el = await panel("/folder/local/Kids", {
      "shoebox/browse": (msg) => ({ items: [], titles: TITLES, path: msg.path, write: true, sharing: ["folder:local/Kids", "folder:*"] }),
      "shoebox/grants": () => ({ grants: [{ who: "everyone", level: "edit", where: "local/Kids" }] }),
    });
    $(el, '[data-v="sharing"]')!.click();
    await settle(el);
    const sharing = dialog(el, "shoebox-sharing")!;
    expect(title(sharing)).toBe("Who may view and edit");
    const editor = sharing.querySelector<LitElement & { levels: Record<string, string>; here: string }>(".grant-editor")!;
    await settle(editor);
    expect([editor.here, editor.levels]).toEqual(["local/Kids", { read: "View", edit: "Edit" }]);
    expect(hass.calls.filter((c) => c.type === "shoebox/grants")).toHaveLength(1);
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

  it("lists again when the connection is back, in place of an error from while it was gone", async () => {
    let connected = false;
    const el = await panel("/folder/local", {
      "shoebox/browse": (msg) => {
        if (!connected) throw { code: "connection_lost", message: "Connection lost" };
        return { items: FOLDER, titles: TITLES, path: msg.path, write: true, sharing: [] };
      },
    });
    expect(text($(el, "wa-callout"))).toBe("Connection lost");
    connected = true;
    hass.emit("ready");
    await settle(el);
    expect($(el, "wa-callout")).toBeNull();
    expect($$(el, ".tile")).toHaveLength(3);
  });

  it("lists a changed file again once it is back, when Home Assistant detached it meanwhile", async () => {
    const el = await panel();
    const before = browsed().length;
    vi.useFakeTimers();
    try {
      el.refreshThumb();
      el.remove();
      vi.advanceTimersByTime(1000);
      expect(browsed().length).toBe(before);
      document.body.append(el);
      vi.advanceTimersByTime(1000);
      expect(browsed().length).toBe(before + 1);
    } finally {
      vi.useRealTimers();
    }
  });
});
