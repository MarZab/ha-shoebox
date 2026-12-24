// The upload queue (upload-queue.ts) on its own, and the list the panel draws from it. Only the
// browser's request is replaced.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../../src/shoebox-panel.js";
import type { ShoeboxPanel } from "../../src/shoebox-panel.js";
import { textsFor } from "../../src/shoebox/i18n.js";
import { UploadQueue } from "../../src/shoebox/upload-queue.js";
import { fakeHass, mount, settle } from "../kit/fake-hass.js";
import { $, $$, text } from "./page.js";

/** The requests sent, answered by hand. */
let sent: FakeRequest[];

class FakeRequest {
  url = "";
  headers: Record<string, string> = {};
  file = "";
  status = 0;
  responseText = "";
  upload: { onprogress?: (e: Partial<ProgressEvent>) => void } = {};
  onload?: () => void;
  onerror?: () => void;
  open(_method: string, url: string): void {
    this.url = url;
  }
  setRequestHeader(name: string, value: string): void {
    this.headers[name] = value;
  }
  send(form: FormData): void {
    this.file = (form.get("file") as File).name;
    sent.push(this);
  }
  answer(status: number, body: unknown): void {
    this.status = status;
    this.responseText = typeof body === "string" ? body : JSON.stringify(body);
    this.onload!();
  }
}

const files = (...names: string[]) => names.map((name) => new File(["x"], name, { type: "image/jpeg" }));
const names = () => sent.map((r) => r.file);

beforeEach(() => {
  sent = [];
  vi.stubGlobal("XMLHttpRequest", FakeRequest);
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  document.body.replaceChildren();
});

function queue(auth: object = { accessToken: "token" }) {
  const hass = { ...fakeHass(), auth };
  const uploaded: (string | undefined)[] = [];
  const changed = vi.fn();
  const q = new UploadQueue({ hass, t: textsFor(hass) }, { changed, uploaded: (u) => uploaded.push(u.path) });
  return { q, uploaded, changed };
}

/** Lets the queue go on after an answer. */
const tick = () => vi.advanceTimersByTimeAsync(0);

describe("UploadQueue", () => {
  it("sends three at a time, and goes on with the others when one is refused", async () => {
    const { q, uploaded } = queue();
    q.add(files("a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg"), "local/My pictures");
    await tick();
    expect(names()).toEqual(["a.jpg", "b.jpg", "c.jpg"]);
    expect(sent[0].url).toBe("/api/shoebox/upload?folder=local%2FMy%20pictures");
    expect(sent[0].headers).toEqual({ Authorization: "Bearer token" });

    sent[1].answer(400, { message: "Only pictures, videos and audio" });
    sent[0].answer(200, { path: "local/My pictures/a (1).jpg" });
    await tick();
    expect(names()).toEqual(["a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg"]);
    for (const r of sent.slice(2)) r.answer(200, { path: `local/My pictures/${r.file}` });
    await tick();

    expect(q.busy).toBe(false);
    expect(q.items.map((u) => u.state)).toEqual(["done", "error", "done", "done", "done"]);
    expect(uploaded).toEqual(["a (1).jpg", "c.jpg", "d.jpg", "e.jpg"].map((n) => `local/My pictures/${n}`));
    // the error stays until the list is closed
    await vi.advanceTimersByTimeAsync(60_000);
    expect(q.items[1].error).toBe("Only pictures, videos and audio");
    q.clear();
    expect(q.items).toEqual([]);
  });

  it.each([
    ["an answer that is not Shoebox's", (r: FakeRequest) => r.answer(413, "<html>"), "The server answered 413."],
    ["no answer", (r: FakeRequest) => r.onerror!(), "Network error"],
  ])("says what went wrong: %s", async (_case, fail, message) => {
    const { q, uploaded, changed } = queue();
    q.add(files("a.jpg"), "local");
    await tick();
    changed.mockClear();
    fail(sent[0]);
    await tick();
    expect(q.items[0]).toMatchObject({ state: "error", error: message });
    expect(changed).toHaveBeenCalled();
    expect(uploaded).toEqual([]);
  });

  it("empties a finished list after a moment, but not when more files came meanwhile", async () => {
    const { q } = queue();
    q.add(files("a.jpg"), "local");
    await tick();
    sent[0].answer(200, { path: "local/a.jpg" });
    await vi.advanceTimersByTimeAsync(3000);
    q.add(files("b.jpg"), "local");
    await vi.advanceTimersByTimeAsync(3000);
    expect(q.items.map((u) => u.file.name)).toEqual(["b.jpg"]); // the finished one made room
    sent[1].answer(200, { path: "local/b.jpg" });
    await vi.advanceTimersByTimeAsync(4000);
    expect(q.items).toEqual([]);
  });

  it("renews an expired login first", async () => {
    const auth = {
      expired: true,
      accessToken: "old",
      refreshAccessToken: async () => {
        auth.accessToken = "new";
      },
    };
    queue(auth).q.add(files("a.jpg"), "local");
    await tick();
    expect(sent[0].headers.Authorization).toBe("Bearer new");
  });
});

describe("uploads in the panel", () => {
  it("shows progress and a refused file, and lists the folder with the new one", async () => {
    vi.useRealTimers();
    const hass = fakeHass({
      "shoebox/browse": (msg) => ({ items: [], titles: { local: "media" }, path: msg.path, write: true, sharing: [] }),
    });
    const el = await mount<ShoeboxPanel>("shoebox-panel", { hass, route: { prefix: "/shoebox", path: "/folder/local" } });
    await settle(el);
    const picker = $<HTMLInputElement>(el, "#picker")!;
    Object.defineProperty(picker, "files", { value: files("a.jpg", "b.exe") });
    picker.dispatchEvent(new Event("change"));
    await settle(el);
    sent[0].upload.onprogress!({ lengthComputable: true, loaded: 1, total: 4 });
    await settle(el);
    expect(text($(el, ".up-head"))).toBe("Uploading 0 of 2");
    expect(text($$(el, ".up .s")[0])).toBe("25 %");
    expect($(el, '[data-v="close-uploads"]')).toBeNull();

    const browsed = hass.calls.length;
    sent[0].answer(200, { path: "local/a (1).jpg" });
    sent[1].answer(400, { message: "Not a picture" });
    await settle(el);
    expect(text($(el, ".up-head"))).toBe("Uploaded 1 of 2");
    expect($$(el, ".up .n").map(text)).toEqual(["a (1).jpg", "b.exe"]);
    expect(text($(el, ".up .err"))).toBe("Not a picture");
    await vi.waitFor(() => expect(hass.calls.slice(browsed)).toEqual([{ type: "shoebox/browse", path: "local" }]));

    $(el, '[data-v="close-uploads"]')!.click();
    await settle(el);
    expect($(el, "#uploads")).toBeNull();
  });
});
