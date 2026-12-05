// Tests of Shoebox's grant editor (grant-editor.ts).

import { afterEach, describe, expect, it } from "vitest";

import { type ShoeboxGrantEditor } from "../../src/shoebox/grant-editor.js";
import { fakeHass, mount, settle } from "../kit/fake-hass.js";

afterEach(() => document.body.replaceChildren());

function entity(entity_id: string, friendly_name: string) {
  return { entity_id, state: "home", attributes: { friendly_name }, last_changed: "", last_updated: "" };
}

type Row = { who: string; level: string; where: string };

function setup(grants: Row[]) {
  const saved: unknown[] = [];
  const hass = fakeHass(
    {
      "shoebox/grants": () => ({ grants }),
      "shoebox/grants/set": (msg) => {
        saved.push(msg.grants);
        return null;
      },
    },
    {
      states: {
        "person.ana": entity("person.ana", "Ana"),
        "assist_satellite.kitchen": entity("assist_satellite.kitchen", "Kitchen"),
      },
      entities: { "assist_satellite.kitchen": { entity_id: "assist_satellite.kitchen", device_id: "dev1" } },
    },
  );
  return { hass, saved };
}

type Select = HTMLElement & { value: string };

const select = (el: ShoeboxGrantEditor, index: number, cls: string) =>
  el.shadowRoot!.querySelectorAll(".grant")[index].querySelector<Select>(`wa-select.${cls}`)!;

/** The options a select offers, as value and label. */
const options = (sel: Select) =>
  [...sel.querySelectorAll<HTMLElement & { value: string }>("wa-option")].map((o) => ({
    value: o.value,
    label: o.textContent!.trim(),
  }));

/** Picks `value` in a select as a user does: the value, then its change event. */
function pick(sel: Select, value: string): void {
  sel.value = value;
  sel.dispatchEvent(new Event("change", { bubbles: true }));
}

type Input = HTMLElement & { value: string | null };
const where = (el: ShoeboxGrantEditor, index: number) =>
  el.shadowRoot!.querySelectorAll(".grant")[index].querySelector<Input>("wa-input.where")!;

const LEVELS = { read: "View", edit: "Edit" };

const button = (el: ShoeboxGrantEditor, cls: string, index = 0) =>
  el.shadowRoot!.querySelectorAll<HTMLElement & { disabled: boolean }>(`ha-button.${cls}`)[index];

describe("shoebox-grant-editor", () => {
  it("shows every grant: who, what and where", async () => {
    const { hass } = setup([
      { who: "person.ana", level: "edit", where: "local/Kids" },
      { who: "person.gone", level: "read", where: "*" },
    ]);
    const el = await mount<ShoeboxGrantEditor>("shoebox-grant-editor", { hass, here: "local", levels: LEVELS });
    await settle(el);
    expect(hass.calls[0]).toEqual({ type: "shoebox/grants" });
    expect([select(el, 0, "who").value, select(el, 0, "level").value, where(el, 0).value]).toEqual([
      "person.ana",
      "edit",
      "local/Kids",
    ]);
    expect(options(select(el, 1, "who"))[0]).toEqual({ value: "person.gone", label: "Unknown (person.gone)" });
    expect(options(select(el, 0, "who")).map((o) => o.value)).toEqual([
      "everyone",
      "admins",
      "automations",
      "person.ana",
      "device:dev1",
    ]);
    // View and Edit only; a grant at another level keeps it, under the kit's name
    expect(options(select(el, 0, "level"))).toEqual([
      { value: "read", label: "View" },
      { value: "edit", label: "Edit" },
    ]);
  });

  it("adds a grant where the user is, changes, removes and saves the whole list", async () => {
    const { hass, saved } = setup([{ who: "person.ana", level: "read", where: "local/Kids" }]);
    const el = await mount<ShoeboxGrantEditor>("shoebox-grant-editor", {
      hass,
      here: "local/Family/2025",
      levels: LEVELS,
    });
    await settle(el);
    expect(button(el, "save").disabled).toBe(true);

    button(el, "add").click();
    await el.updateComplete;
    expect(el.grants!.at(-1)).toEqual({ who: "everyone", level: "read", where: "local/Family/2025" });
    expect(el.shadowRoot!.querySelector(".warning")).not.toBeNull();

    pick(select(el, 1, "who"), "person.ana");
    pick(select(el, 0, "level"), "edit");
    const field = where(el, 0);
    field.value = "local/Kids/2025";
    field.dispatchEvent(new Event("input", { bubbles: true }));
    let changed = 0;
    el.addEventListener("grants-changed", () => changed++);
    await el.save();
    await el.updateComplete;
    expect(saved).toEqual([
      [
        { who: "person.ana", level: "edit", where: "local/Kids/2025" },
        { who: "person.ana", level: "read", where: "local/Family/2025" },
      ],
    ]);
    expect([changed, el.dirty]).toEqual([1, false]);

    button(el, "remove", 0).click();
    await el.updateComplete;
    expect(el.grants!.length).toBe(1);
  });

  it("starts a new grant on every media folder at the top", async () => {
    const { hass } = setup([]);
    const el = await mount<ShoeboxGrantEditor>("shoebox-grant-editor", { hass, here: "", levels: LEVELS });
    await settle(el);
    expect(el.shadowRoot!.textContent).toContain("Nobody has access yet.");
    button(el, "add").click();
    await el.updateComplete;
    expect(el.grants).toEqual([{ who: "everyone", level: "read", where: "*" }]);
  });

  it("shows Home Assistant's refusal", async () => {
    const hass = fakeHass({
      "shoebox/grants": () => {
        throw { code: "home_assistant_error", message: "You are not allowed to do this." };
      },
    });
    const el = await mount<ShoeboxGrantEditor>("shoebox-grant-editor", { hass, here: "" });
    await settle(el);
    expect(el.shadowRoot!.querySelector(".error")!.textContent).toBe("You are not allowed to do this.");
    // Nothing to save after a failed load: a save would replace the grants that are there.
    expect(button(el, "save")).toBeUndefined();
    expect(el.grants).toBeUndefined();
  });
});
