// The picture viewer and editor (viewer.ts), opened from the panel, and its crop element (crop.ts).
// happy-dom loads no pictures: they count as loaded here.

import type { LitElement } from "lit";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../../src/shoebox-panel.js";
import type { ShoeboxPanel } from "../../src/shoebox-panel.js";
import type { ShoeboxCrop } from "../../src/shoebox/crop.js";
import type { Box, Item, PictureInfo } from "../../src/shoebox/files.js";
import type { WsMessage } from "../../src/kit/types.js";
import { type FakeHass, fakeHass, mount, settle } from "../kit/fake-hass.js";
import { $, later, press, text, toasts } from "./page.js";

const ITEMS: Item[] = ["a.jpg", "b.jpg"].map((name) => ({ path: `local/${name}`, name, type: "image", write: true }));
const info = (path: unknown, crop: Box | null = null): PictureInfo => ({
  view: `/view/${path}`, base: `/base/${path}`, width: 400, height: 300, format: "JPEG", editable: true, crop,
});

let complete: { mockReturnValue(value: boolean): unknown };

beforeEach(() => {
  complete = vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

/** The panel with the viewer open on a.jpg. */
async function open(handlers: Record<string, (msg: WsMessage) => unknown> = {}) {
  const hass: FakeHass = fakeHass({
    "shoebox/browse": (msg) => ({ items: ITEMS, titles: { local: "media" }, path: msg.path, write: true, sharing: [] }),
    "shoebox/info": (msg) => info(msg.path, [0.1, 0.2, 0.5, 0.6]),
    "shoebox/edit": (msg) => info(msg.path),
    ...handlers,
  });
  const panel = await mount<ShoeboxPanel>("shoebox-panel", { hass, route: { prefix: "/shoebox", path: "/folder/local" } });
  await settle(panel);
  $(panel, '.tile[aria-label="a.jpg"]')!.click();
  const viewer = $<LitElement>(panel, "shoebox-viewer")!;
  await settle(viewer);
  return { panel, viewer, edits: () => hass.calls.filter((c) => c.type === "shoebox/edit") };
}

async function click(viewer: LitElement, v: string): Promise<void> {
  $(viewer, `[data-v="${v}"]`)!.click();
  await settle(viewer);
}

const crop = (viewer: LitElement) => $<ShoeboxCrop>(viewer, "shoebox-crop");
const picture = (viewer: LitElement) => $(viewer, ".viewer img")?.getAttribute("src");
const rounded = (box: Box | null | undefined) => box?.map((n) => Number(n.toFixed(4)));

describe("shoebox-viewer", () => {
  it("saves the turn and the crop together, once", async () => {
    const answer = later<PictureInfo>();
    const { viewer, edits } = await open({ "shoebox/edit": () => answer.promise });
    await click(viewer, "edit");
    await click(viewer, "turn-right");
    $(viewer, '[data-v="save-crop"]')!.click(); // a double click
    await click(viewer, "save-crop");
    expect(edits()).toEqual([{ type: "shoebox/edit", path: "local/a.jpg", rotate: 90, crop: expect.anything() }]);
    expect(rounded(edits()[0].crop as Box)).toEqual([0.4, 0.1, 0.8, 0.5]); // turned with the picture

    answer.resolve({ ...info("local/a.jpg"), view: "/view/turned" });
    await settle(viewer);
    expect(crop(viewer)).toBeNull();
    expect(picture(viewer)).toBe("/view/turned");
  });

  it.each([
    ["Cancel", (viewer: LitElement) => $(viewer, '[data-v="cancel-crop"]')!.click()],
    ["Escape", (viewer: LitElement) => press(crop(viewer)!, "Escape")],
  ])("%s goes back to the picture and drops the edit", async (_name, leave) => {
    const { viewer, edits } = await open();
    await click(viewer, "edit");
    await click(viewer, "turn-left");
    leave(viewer);
    await settle(viewer);
    expect(crop(viewer)).toBeNull();
    expect(viewer.isConnected).toBe(true);
    expect(picture(viewer)).toBe("/view/local/a.jpg");
    await click(viewer, "edit");
    expect([crop(viewer)!.turn, crop(viewer)!.box]).toEqual([0, [0.1, 0.2, 0.5, 0.6]]);
    expect(edits()).toEqual([]);
  });

  it("keeps the editor open with the edit when saving fails", async () => {
    const { panel, viewer } = await open({
      "shoebox/edit": () => {
        throw { code: "home_assistant_error", message: "Disk full" };
      },
    });
    const shown = toasts(panel);
    await click(viewer, "edit");
    await click(viewer, "turn-right");
    await click(viewer, "save-crop");
    expect(shown).toEqual([expect.stringContaining("Disk full")]);
    expect(crop(viewer)!.turn).toBe(90);
    expect($(viewer, '[data-v="save-crop"]')!.hasAttribute("disabled")).toBe(false);
  });

  it("ignores a late answer for the picture before", async () => {
    const first = later<PictureInfo>();
    const { viewer } = await open({
      "shoebox/info": (msg) => (msg.path === "local/a.jpg" ? first.promise : info(msg.path)),
    });
    press($(viewer, "wa-dialog")!, "ArrowRight");
    await settle(viewer);
    first.resolve(info("local/a.jpg"));
    await settle(viewer);
    expect(picture(viewer)).toBe("/view/local/b.jpg");
    expect(text($(viewer, ".dlg-title"))).toBe("b.jpg");
  });

  it("can still save after a turn when the picture itself does not load", async () => {
    const { viewer, edits } = await open();
    await click(viewer, "edit");
    complete.mockReturnValue(false);
    const listen = vi.spyOn(HTMLImageElement.prototype, "addEventListener");
    await click(viewer, "turn-right");
    (listen.mock.contexts[0] as HTMLImageElement).dispatchEvent(new Event("error"));
    await settle(viewer);
    await click(viewer, "save-crop");
    expect(edits()).toMatchObject([{ rotate: 90 }]);
  });
});

describe("shoebox-crop", () => {
  it.each<[string, Box | null, string, boolean, Box]>([
    ["an arrow key moves the rectangle", [0.2, 0.2, 0.6, 0.6], "ArrowRight", false, [0.21, 0.2, 0.61, 0.6]],
    ["Shift with an arrow key resizes it", [0.2, 0.2, 0.6, 0.6], "ArrowDown", true, [0.2, 0.2, 0.6, 0.61]],
    ["the first key makes one over the whole picture", null, "ArrowLeft", true, [0, 0, 0.99, 1]],
  ])("%s", async (_name, box, key, shift, want) => {
    const el = await mount<ShoeboxCrop>("shoebox-crop", { src: "/base", box });
    press($(el, ".stage")!, key, shift);
    await el.updateComplete;
    expect(rounded(el.box)).toEqual(want);
    expect($(el, ".box")!.hidden).toBe(false);
  });

  it("turns the rectangle with the picture, and back", async () => {
    const el = await mount<ShoeboxCrop>("shoebox-crop", { src: "/base", box: [0.1, 0.2, 0.5, 0.6] });
    await el.rotate(-90);
    expect([el.turn, rounded(el.box)]).toEqual([270, [0.2, 0.5, 0.6, 0.9]]);
    await el.rotate(90);
    expect([el.turn, rounded(el.box)]).toEqual([0, [0.1, 0.2, 0.5, 0.6]]);
  });
});
