// What the panel knows about files and folders, and the pure helpers around them: paths, kinds,
// sizes, the remembered view, the panel's URL and reading the start of a text file. No DOM at
// import time (tested in frontend/test/shoebox/helpers.test.ts).

/** A file or folder as the shoebox/browse and shoebox/search commands list it. */
export interface Item {
  /** "local/Family/beach.jpg": the media folder's ID, then the path inside it. */
  path: string;
  name: string;
  type: "folder" | "image" | "video" | "file";
  size?: number;
  /** Seconds since the epoch. */
  modified?: number;
  /** A signed thumbnail URL (a picture, or a video's poster still). */
  thumb?: string;
  /** A signed URL that plays a video at a transcoded tier (a bounded H.264/MP4, never the raw
   * file); set on video items only. The server versions it by the file's mtime. */
  video?: string;
  /** The user may rename, move, delete or edit it (their grants; the server checks again). */
  write?: boolean;
}

/** A listing: shoebox/browse (path) and shoebox/search (more). */
export interface Listing {
  items: Item[];
  /** The chosen media folders: ID to the name Home Assistant's media browser shows. */
  titles: Record<string, string>;
  path?: string;
  more?: boolean;
  /** shoebox/browse: the user may upload and make folders here. */
  write?: boolean;
  /** shoebox/browse: the grants the user may change ("folder:local/Kids", ...), narrowest first. */
  sharing?: string[];
}

/** shoebox/info and shoebox/edit: a picture with its edits. */
export interface PictureInfo {
  view: string;
  base: string;
  width: number;
  height: number;
  format?: string;
  editable?: boolean;
  /** [left, top, right, bottom] in fractions, or null. */
  crop: Box | null;
}

export type Box = [number, number, number, number];

export const UPLOAD_URL = "/api/shoebox/upload";
export const DOWNLOAD_URL = "/api/shoebox/download";
export const RENDER_URL = "/api/shoebox/render";
export const TEXT_LIMIT = 256 * 1024;
export const MARKDOWN = /\.(md|markdown)$/i;
// video types by extension, for asking the browser whether it plays them
export const VIDEO_TYPES: Record<string, string> = {
  mp4: "video/mp4", m4v: "video/mp4", mov: "video/quicktime", webm: "video/webm", mkv: "video/x-matroska",
  ogv: "video/ogg", "3gp": "video/3gpp", "3g2": "video/3gpp2", ts: "video/mp2t", m2ts: "video/mp2t", mts: "video/mp2t",
  avi: "video/x-msvideo", wmv: "video/x-ms-wmv", mpg: "video/mpeg", mpeg: "video/mpeg", flv: "video/x-flv",
};
export const VIDEO = new RegExp(`\\.(${Object.keys(VIDEO_TYPES).join("|")})$`, "i");
export const AUDIO = /\.(mp3|m4a|aac|flac|ogg|oga|opus|wav)$/i;

export const base = (p: string): string => String(p).split("/").pop() ?? "";
export const parent = (p: string): string => (String(p).includes("/") ? String(p).slice(0, String(p).lastIndexOf("/")) : "");

export const sizeText = (n: number): string =>
  n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} kB` : `${(n / 1048576).toFixed(1)} MB`;

// other files open as text; one that is not text says so (checked when it opens, on its first bytes)
export const previewable = (it: Item): boolean => it.type === "file" && !VIDEO.test(it.name) && !AUDIO.test(it.name);

// A video (the server's own classification) plays from its transcoded tier, which is always an
// H.264/MP4 the browser decodes; the file it then cannot decode shows a message in the player.
export const playable = (it: Item): boolean => it.type === "video" && Boolean(it.video);

export type View = "auto" | "grid" | "list";
export const VIEWS: View[] = ["auto", "grid", "list"];
const VIEW_KEY = "shoebox-view";
// The view is remembered per browser, as in Home Assistant's media browser; storage may be off
export const storedView = (): View => {
  try {
    const v = localStorage.getItem(VIEW_KEY);
    return VIEWS.includes(v as View) ? (v as View) : "auto";
  } catch {
    return "auto";
  }
};
export const storeView = (v: View): void => {
  try {
    localStorage.setItem(VIEW_KEY, v);
  } catch {
    /* not remembered */
  }
};

/** auto: a grid where there are pictures or videos to see, a list for documents and folders. */
export const shownView = (view: View, items: Item[]): "grid" | "list" =>
  view === "auto" ? (items.some((i) => i.type === "image" || i.type === "video") ? "grid" : "list") : view;

/** The folder a panel address names: <prefix>/folder/local/Family ("" for the top level, also
 * for a malformed address). */
export function folderOfRoute(path: string | undefined): string {
  const p = (path ?? "").replace(/^\/+/, "");
  try {
    if (p.startsWith("folder/")) return p.slice(7).split("/").map(decodeURIComponent).join("/");
  } catch {
    // a malformed address: the top level
  }
  return "";
}

/** The panel's address for a folder; with one media folder, that folder is the top level. */
export function routeOf(prefix: string, folder: string, single: string | null): string {
  const f = folder && folder === single ? "" : folder;
  return f ? `${prefix}/folder/${f.split("/").map(encodeURIComponent).join("/")}` : prefix;
}

/** A path as Home Assistant's media browser names it: the media folder by its directory's name;
 * with one media folder, "Media" (mediaLabel) stands for it. */
export function shownPath(path: string, single: string | null, titles: Record<string, string> | undefined, mediaLabel: string): string {
  const [first, ...rest] = String(path).split("/");
  const name = single && first === single ? mediaLabel : (titles?.[first] ?? first);
  return [name, ...rest].join("/");
}

/** The folders a Move may go to: not where the item is, not the folder itself or below it. */
export const moveAllowed = (item: Item, folder: string): boolean =>
  !(folder === parent(item.path) || (item.type === "folder" && (folder === item.path || folder.startsWith(`${item.path}/`))));

/** The start of a text file as the download view answered a Range request: the text, or an
 * error for one that is not text. A character cut at the end of the range is dropped, not taken
 * for binary data; a file that is not UTF-8 is read in the regional code page (older Windows and
 * subtitle files), Central European for Slovenian. */
export function decodeStart(bytes: Uint8Array, size: number, lang: string): string | null {
  if (bytes.includes(0)) return null;
  const decoder = new TextDecoder("utf-8", { fatal: true });
  for (let cut = 0; cut <= (size > bytes.length ? 3 : 0); cut++) {
    try {
      return decoder.decode(bytes.subarray(0, bytes.length - cut));
    } catch {
      // try one byte shorter
    }
  }
  return new TextDecoder(lang.startsWith("sl") ? "windows-1250" : "windows-1252").decode(bytes);
}

/** The full size from a Content-Range header ("bytes 0-9/1234"), else the bytes received. */
export const rangeSize = (header: string | null, received: number): number =>
  Number((header ?? "").split("/")[1]) || received;
