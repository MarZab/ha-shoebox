// The Preview dialog's knobs (display.ts) as data: the presets for common displays, the device URL
// parameters they make and how a change to one knob changes the others. No DOM (tested in
// frontend/test/shoebox/display-params.test.ts).

export interface Knobs {
  preset: string;
  width: number | string;
  height: number | string;
  fit: string;
  colors: string;
  custom: string;
  dither: string;
  format: string;
  contrast: number | string;
  saturation: number | string;
  brightness: number | string;
}

interface Preset {
  label: string;
  width: number;
  height: number;
  colors: string;
  saturation?: number;
  contrast?: number;
}

// Common displays: size and the palette their panel shows
export const PRESETS: Record<string, Preset> = {
  lcd_800x480: { label: "LCD 800 × 480 (ESP32-S3/P4 7\")", width: 800, height: 480, colors: "full" },
  lcd_1024x600: { label: "LCD 1024 × 600", width: 1024, height: 600, colors: "full" },
  lcd_320x240: { label: "LCD 320 × 240 (ILI9341)", width: 320, height: 240, colors: "full" },
  epd_800x480_bw: { label: "E-paper 7.5\" 800 × 480, black and white", width: 800, height: 480, colors: "bw" },
  epd_800x480_spectra6: { label: "E-paper 7.3\" 800 × 480, Spectra 6", width: 800, height: 480, colors: "spectra6", saturation: 1.4, contrast: 1.1 },
  epd_600x448_acep7: { label: "E-paper 5.65\" 600 × 448, 7 colours", width: 600, height: 448, colors: "acep7", saturation: 1.3 },
  epd_400x300_gray4: { label: "E-paper 4.2\" 400 × 300, 4 greys", width: 400, height: 300, colors: "gray4" },
  epd_296x128_bw: { label: "E-paper 2.9\" 296 × 128, black and white", width: 296, height: 128, colors: "bw" },
};

export const DEFAULTS = { fit: "cover", colors: "full", custom: "", dither: "floyd", format: "auto", contrast: 1, saturation: 1, brightness: 1 };

export const FIRST_PRESET = "lcd_800x480";

/** Every knob as a preset sets it. */
export function presetValues(key: string): Omit<Knobs, "preset"> {
  const { label: _label, ...values } = PRESETS[key];
  return { ...DEFAULTS, ...values };
}

export const initialKnobs = (): Knobs => ({ preset: FIRST_PRESET, ...presetValues(FIRST_PRESET) });

/** The knobs after a change: a preset fills every knob; a knob changed by hand makes the preset
 * "custom" (Own settings), as it is no longer the preset it was. */
export function changeKnobs(data: Knobs, patch: Partial<Knobs>): Knobs {
  const next = { ...data, ...patch };
  if (next.preset !== data.preset && next.preset !== "custom") return { ...next, ...presetValues(next.preset) };
  const changed = (Object.keys(next) as (keyof Knobs)[]).some((k) => k !== "preset" && next[k] !== data[k]);
  return changed ? { ...next, preset: "custom" } : next;
}

/** The device URL parameters for the knobs, without the ones left at their defaults. */
export function deviceParams(d: Knobs): URLSearchParams {
  const p = new URLSearchParams({ width: String(d.width), height: String(d.height), fit: d.fit });
  const colors = d.colors === "custom" ? d.custom.replace(/\s+/g, "") : d.colors;
  if (d.colors !== "full" && colors) {
    p.set("colors", colors);
    if (d.dither === "none") p.set("dither", "none");
  }
  if (d.format !== "auto") p.set("format", d.format);
  for (const k of ["contrast", "saturation", "brightness"] as const) if (Number(d[k]) !== 1) p.set(k, String(Number(d[k])));
  return p;
}

/** Commas may stand in a query: own colours read better without %2C. */
export const paramText = (p: URLSearchParams): string => p.toString().replace(/%2C/gi, ",");

/** The render view's query for the preview: the same options, and cache=0, as every knob change
 * is a new picture that would only push useful ones out of the cache. */
export function renderQuery(path: string, params: URLSearchParams): URLSearchParams {
  const query = new URLSearchParams({ path, size: `${params.get("width")}x${params.get("height")}`, fit: params.get("fit") ?? "", cache: "0" });
  for (const [k, v] of params) if (!["width", "height", "fit"].includes(k)) query.set(k, v);
  return query;
}
