// The video editor (video-editor.ts), opened from the panel: what Save sends.

import type { LitElement } from "lit";
import { afterEach, describe, expect, it } from "vitest";

import "../../src/shoebox-panel.js";
import type { ShoeboxPanel } from "../../src/shoebox-panel.js";
import type { Item } from "../../src/shoebox/files.js";
import type { WsMessage } from "../../src/kit/types.js";
import { fakeHass, mount, settle } from "../kit/fake-hass.js";
import { $, press, text, toasts } from "./page.js";

const CLIP: Item = { path: "local/clip.mov", name: "clip.mov", type: "video", video: "/play", write: true };
const TRIM = { type: "shoebox/video-trim", path: CLIP.path, start: 1, end: 8 };
const HERO = { type: "shoebox/video-edit", path: CLIP.path, seconds: 4 };

afterEach(() => document.body.replaceChildren());

/** The editor open on a Live Photo's clip of 10 s, kept from 0 to 8 s, its still at 3 s. */
async function open(handlers: Record<string, (msg: WsMessage) => unknown> = {}) {
  const stills = { duration: 8, media_duration: 10, window: { start: 0, end: 8 }, still: 3, frames: ["/1", "/2"] };
  const hass = fakeHass({
    "shoebox/browse": (msg) => ({ items: [CLIP], titles: { local: "media" }, path: msg.path, write: true, sharing: [] }),
    "shoebox/video-stills": () => stills,
    "shoebox/video-poster": () => ({ url: "/poster" }),
    "shoebox/video-trim": (msg) => {
      stills.window = { start: msg.start as number, end: msg.end as number };
    },
    "shoebox/video-edit": (msg) => {
      stills.still = msg.seconds as number;
    },
    ...handlers,
  });
  const panel = await mount<ShoeboxPanel>("shoebox-panel", { hass, route: { prefix: "/shoebox", path: "/folder/local" } });
  await settle(panel);
  $(panel, ".tile")!.click();
  const player = $<LitElement>(panel, "shoebox-file")!;
  await settle(player);
  $(player, '[data-v="edit-video"]')!.click();
  const editor = $<LitElement>(panel, "shoebox-video-editor")!;
  await settle(editor);
  const sent = () => hass.calls.filter((c) => ["shoebox/video-trim", "shoebox/video-edit"].includes(c.type));
  return { editor, sent, shown: toasts(panel) };
}

/** Moves a marker by a second with the keyboard. */
async function move(editor: LitElement, marker: "start" | "end" | "hero", key: "ArrowLeft" | "ArrowRight"): Promise<void> {
  press($(editor, `[data-grab="${marker}"]`)!, key, true);
  await editor.updateComplete;
}

const button = (editor: LitElement) => $(editor, '[data-v="save"]')!;
const canSave = (editor: LitElement) => !button(editor).hasAttribute("disabled");

async function save(editor: LitElement): Promise<void> {
  button(editor).click();
  await settle(editor);
}

describe("shoebox-video-editor", () => {
  it("offers Save only while something differs from the file", async () => {
    const { editor, sent } = await open();
    expect(canSave(editor)).toBe(false);
    await move(editor, "start", "ArrowRight");
    expect(canSave(editor)).toBe(true);
    await move(editor, "start", "ArrowLeft");
    expect(canSave(editor)).toBe(false);
    await save(editor);
    expect(sent()).toEqual([]);
  });

  it.each([
    ["the trim", ["start"], [TRIM]],
    ["the still", ["hero"], [HERO]],
    ["both, the trim first", ["hero", "start"], [TRIM, HERO]],
  ] as const)("sends only what changed: %s", async (_name, markers, want) => {
    const { editor, sent, shown } = await open();
    for (const marker of markers) await move(editor, marker, "ArrowRight");
    await save(editor);
    expect(sent()).toEqual(want);
    expect(shown).toEqual(["Saved."]);
    expect(canSave(editor)).toBe(false);
  });

  it("shows an error and keeps the change", async () => {
    const { editor, shown } = await open({
      "shoebox/video-trim": () => {
        throw { code: "home_assistant_error", message: "Cannot trim this clip" };
      },
    });
    await move(editor, "start", "ArrowRight");
    await save(editor);
    expect(shown).toEqual([expect.stringContaining("Cannot trim this clip")]);
    expect(text($(editor, ".times"))).toContain("1.00–8.00 s");
    expect(canSave(editor)).toBe(true);
  });

  it("knows the file is trimmed when only the still failed", async () => {
    const { editor, sent } = await open({
      "shoebox/video-edit": () => {
        throw { code: "home_assistant_error", message: "No still in this clip" };
      },
    });
    await move(editor, "start", "ArrowRight");
    await move(editor, "hero", "ArrowRight");
    await save(editor);
    await save(editor);
    expect(sent()).toEqual([TRIM, HERO, HERO]); // the trim is not sent again
    // back to where it was before: a change to the file now
    await move(editor, "hero", "ArrowLeft");
    await move(editor, "start", "ArrowLeft");
    expect(canSave(editor)).toBe(true);
  });
});
