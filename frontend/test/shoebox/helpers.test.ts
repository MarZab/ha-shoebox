// The panel's pure helpers: paths and addresses (files.ts), the crop maths (crop-math.ts), the
// Preview dialog's knobs (display-params.ts) and the texts (i18n.ts).

import { describe, expect, it } from "vitest";

import { cropToSave, dragTo, fitAspect, keyStep, rotateBox, startDrag } from "../../src/shoebox/crop-math.js";
import { changeKnobs, deviceParams, initialKnobs, paramText, renderQuery } from "../../src/shoebox/display-params.js";
import { decodeStart, folderOfRoute, type Item, moveAllowed, rangeSize, routeOf, shownPath, shownView, sizeText } from "../../src/shoebox/files.js";
import { textsFor } from "../../src/shoebox/i18n.js";
import { moveHandle, nearestHandle } from "../../src/shoebox/video-math.js";
import type { Box } from "../../src/shoebox/files.js";
import { fakeHass } from "../kit/fake-hass.js";

const near = (a: Box | null, b: Box) => a!.forEach((x, i) => expect(x).toBeCloseTo(b[i], 6));

describe("paths and addresses", () => {
  it.each([
    ["", ""],
    ["/", ""],
    ["folder/local/Family", "local/Family"],
    ["/folder/local/2024%20Summer/a%2Fb", "local/2024 Summer/a/b"],
    ["folder/local/%E0%A4%A", ""], // malformed: the top level
    ["other", ""],
  ])("the address %j opens %j", (path, folder) => expect(folderOfRoute(path)).toBe(folder));

  it("makes the address of a folder; with one media folder that folder is the top", () => {
    expect(routeOf("/shoebox", "local/2024 Summer", null)).toBe("/shoebox/folder/local/2024%20Summer");
    expect(routeOf("/shoebox", "local", "local")).toBe("/shoebox");
    expect(routeOf("/shoebox", "", null)).toBe("/shoebox");
  });

  it("names media folders as Home Assistant's media browser does", () => {
    expect(shownPath("local/Family", "local", { local: "media" }, "Media")).toBe("Media/Family");
    expect(shownPath("nas/Photos", null, { local: "media", nas: "NAS" }, "Media")).toBe("NAS/Photos");
    expect(shownPath("other/x", null, {}, "Media")).toBe("other/x");
  });

  it("offers no Move to where an item is or into itself", () => {
    const folder: Item = { path: "local/A", name: "A", type: "folder" };
    const file: Item = { path: "local/A/x.jpg", name: "x.jpg", type: "image" };
    expect([moveAllowed(folder, "local"), moveAllowed(folder, "local/A"), moveAllowed(folder, "local/A/B"), moveAllowed(folder, "local/AB")]).toEqual(
      [false, false, false, true],
    );
    expect([moveAllowed(file, "local/A"), moveAllowed(file, "local")]).toEqual([false, true]);
  });

  it("shows a grid when there are pictures (auto), sizes in B, kB and MB", () => {
    expect(shownView("auto", [{ path: "a", name: "a", type: "file" }])).toBe("list");
    expect(shownView("auto", [{ path: "a", name: "a", type: "image" }])).toBe("grid");
    expect(shownView("list", [{ path: "a", name: "a", type: "image" }])).toBe("list");
    expect([sizeText(512), sizeText(2048), sizeText(3 * 1048576)]).toEqual(["512 B", "2 kB", "3.0 MB"]);
  });
});

describe("text files", () => {
  const utf8 = (s: string) => new TextEncoder().encode(s);

  it("drops a character cut at the end of the range, refuses binary data, reads old code pages", () => {
    const bytes = utf8("abc čž");
    expect(decodeStart(bytes.subarray(0, bytes.length - 1), 100, "en")).toBe("abc č"); // ž cut in half
    expect(decodeStart(new Uint8Array([65, 0, 66]), 3, "en")).toBeNull();
    expect(decodeStart(new Uint8Array([0x9a, 0x9e]), 2, "sl")).toBe("šž"); // windows-1250
    expect(decodeStart(new Uint8Array([0xe9]), 1, "en")).toBe("é"); // windows-1252
  });

  it("reads the full size from Content-Range", () => {
    expect(rangeSize("bytes 0-9/1234", 10)).toBe(1234);
    expect(rangeSize(null, 10)).toBe(10);
  });
});

describe("crop maths", () => {
  const box: Box = [0.1, 0.2, 0.5, 0.6];

  it("turns the rectangle with the picture; four turns bring it back", () => {
    near(rotateBox(box, 90), [0.4, 0.1, 0.8, 0.5]);
    let b = box;
    for (let i = 0; i < 4; i++) b = rotateBox(b, -90);
    near(b, box);
  });

  it("fits an aspect ratio around the centre, inside the picture", () => {
    near(fitAspect(null, 2), [0, 0.25, 1, 0.75]);
    near(fitAspect([0.8, 0, 1, 1], 1), [0.8, 0.4, 1, 0.6]);
  });

  it("moves by keys inside the picture, and resizes keeping the ratio", () => {
    near(keyStep([0, 0, 0.5, 0.5], -1, 0, false, null), [0, 0, 0.5, 0.5]);
    near(keyStep([0, 0, 0.5, 0.5], 1, 1, false, null), [0.01, 0.01, 0.51, 0.51]);
    near(keyStep([0, 0, 0.5, 0.25], 1, 0, true, 2), [0, 0, 0.51, 0.255]);
    near(keyStep([0.6, 0, 1, 0.2], 1, 0, true, 2), [0.6, 0, 1, 0.2]); // already at the right edge
  });

  it("draws, moves and resizes by dragging", () => {
    const fresh = startDrag(null, 0.2, 0.2, undefined);
    expect(dragTo(fresh, 0.21, 0.21, null)).toBeNull(); // too small to show yet
    near(dragTo(fresh, 0.1, 0.6, null), [0.1, 0.2, 0.2, 0.6]);
    near(dragTo(startDrag(box, 0.3, 0.4, undefined), 0.9, 0.4, null), [0.6, 0.2, 1, 0.6]); // moved, stops at the edge
    near(dragTo(startDrag(box, 0, 0, "nw"), 0.3, 0.4, 1), [0.3, 0.4, 0.5, 0.6]); // from the opposite corner
  });

  it("saves the whole picture as no crop, and keeps the rest inside it", () => {
    expect(cropToSave(null)).toBeNull();
    expect(cropToSave([0, 0.0001, 1, 0.9999])).toBeNull();
    expect(cropToSave([-0.01, 0.1, 0.5, 1.02])).toEqual([0, 0.1, 0.5, 1]);
  });
});

describe("Preview knobs", () => {
  it("leaves defaults out of the device URL and keeps own colours readable", () => {
    const d = initialKnobs();
    expect(paramText(deviceParams(d))).toBe("width=800&height=480&fit=cover");
    const own = changeKnobs(d, { colors: "custom", custom: "000000, ffffff", dither: "none", format: "png", contrast: 1.5 });
    expect(paramText(deviceParams(own))).toBe("width=800&height=480&fit=cover&colors=000000,ffffff&dither=none&format=png&contrast=1.5");
  });

  it("fills every knob from a preset; a knob changed by hand makes it Own settings", () => {
    const spectra = changeKnobs(initialKnobs(), { preset: "epd_800x480_spectra6" });
    expect(spectra).toMatchObject({ preset: "epd_800x480_spectra6", colors: "spectra6", saturation: 1.4, contrast: 1.1, brightness: 1 });
    expect(changeKnobs(spectra, { width: 640 })).toMatchObject({ preset: "custom", width: 640, colors: "spectra6" });
    expect(changeKnobs(spectra, { width: 800 }).preset).toBe("epd_800x480_spectra6"); // nothing changed
  });

  it("asks the render view for the same picture, not cached", () => {
    const q = renderQuery("local/a.jpg", deviceParams(changeKnobs(initialKnobs(), { colors: "bw" })));
    expect(Object.fromEntries(q)).toEqual({ path: "local/a.jpg", size: "800x480", fit: "cover", cache: "0", colors: "bw" });
  });
});

describe("texts", () => {
  it("follow the profile's language, with each language's plural forms and English for the rest", () => {
    const sl = textsFor(fakeHass({}, { language: "en", locale: { language: "sl" } }));
    expect([1, 2, 3, 5].map((count) => sl("items", { count }))).toEqual(["1 element", "2 elementa", "3 elementi", "5 elementov"]);
    expect(sl("delete_title", { name: "a.jpg" })).toBe("Izbrišem a.jpg?");
    const de = textsFor(fakeHass({}, { language: "de" }));
    expect(de("items", { count: 1 })).toBe("1 item");
  });
});

describe("the trim range maths", () => {
  // start = 1, end = 3 on a 4 s clip
  it.each<[number, "start" | "end"]>([
    [0.5, "start"], // nearer the start handle
    [2.6, "end"], // nearer the end handle
    [2, "start"], // a tie goes to start
  ])("a grab at %j s takes the %s handle", (at, which) => expect(nearestHandle(at, 1, 3)).toBe(which));

  it("moves a handle, clamped inside the clip and kept apart from the other", () => {
    expect(moveHandle("start", 2.5, 1, 3, 4)).toEqual([2.5, 3]); // free move
    expect(moveHandle("start", 5, 1, 3, 4)).toEqual([2.9, 3]); // not past end − gap
    expect(moveHandle("start", -1, 1, 3, 4)).toEqual([0, 3]); // not before 0
    expect(moveHandle("end", 0, 1, 3, 4)).toEqual([1, 1.1]); // not before start + gap
    expect(moveHandle("end", 10, 1, 3, 4)).toEqual([1, 4]); // not past the duration
  });
});
