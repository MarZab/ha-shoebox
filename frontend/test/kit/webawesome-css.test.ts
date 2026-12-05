// Tests of the build's warning about element names in plain CSS strings (from
// ha-integration-kit; do not edit, `mise run kit:update` replaces frontend/test/kit/).
import { describe, expect, it } from "vitest";

import { plainCssNames, stringLiterals } from "../../../tools/kit/scripts/webawesome.ts";

const elements = ["button", "input", "select", "dropdown-item"];
const find = (code: string) => plainCssNames(code, elements, ["button"]);

describe("element names in plain CSS strings", () => {
  it("finds selectors in plain strings and untagged template literals", () => {
    const code = [
      'const A = "wa-input { color: red }";',
      "const B = unsafeCSS(`",
      "  ha-button.x { margin: 0 }",
      "  .row > wa-select::part(base), wa-dropdown-item:hover {}",
      "`);",
    ].join("\n");
    expect(find(code)).toEqual([
      { name: "wa-input", line: 1 },
      { name: "ha-button", line: 3 },
      { name: "wa-select", line: 4 },
      { name: "wa-dropdown-item", line: 4 },
    ]);
  });

  it("leaves what the build renames, and what is no selector", () => {
    const code = [
      "const s = css`wa-input { color: red }`;",
      "const t = html`<wa-button class=\"x\"></wa-button>`;",
      "const o = html`<wa-option value=${v} ?disabled=${d}>${label}</wa-option>`;",
      'el.innerHTML = "<wa-button>Go</wa-button>";',
      'el.querySelector("wa-input.name");',
      'this.renderRoot.querySelectorAll<HTMLElement>("ha-button, wa-select");',
      'el.addEventListener("wa-select", go);',
      '// wa-input { } in a comment',
      "/* ha-button.x {} */",
      "const C = `/* the fields (wa-input, wa-select): by class */ .x {}`;",
      'const other = "ha-card { }"; // not one of the kit\'s',
      "const word = \"the wa-button\";",
      'import "../kit/wa-input.js";',
      'const url = "/local/wa-select.png";',
    ].join("\n");
    expect(find(code)).toEqual([]);
  });

  it("reads template literals with ${...} parts", () => {
    const code = "const a = `x ${f(\"wa-input {}\")} y`;\nconst b = `wa-select {`;";
    expect(stringLiterals(code).map((s) => s.text)).toEqual(["x ", "wa-input {}", " y", "wa-select {"]);
    expect(find(code)).toEqual([
      { name: "wa-input", line: 1 },
      { name: "wa-select", line: 2 },
    ]);
  });
});
