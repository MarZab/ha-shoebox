// The admin sidebar panel "Shoebox" of the shoebox component: files and folders in the chosen media
// folders (thumbnails, upload by drop or picker, rename, move, delete, rotate, crop, text preview, video player,
// download). Plain ES modules, no build step. Built from the HA frontend's own elements
// (ha-top-app-bar-fixed, which brings the sidebar menu button, ha-card, ha-icon, ha-icon-button, ha-dropdown, ha-dialog, ha-button, ha-input,
// ha-alert, ha-spinner) and HA theme variables only. Those elements are HA internals: check
// the panel after an HA update.
import { translator } from "./i18n.js";
import "./crop.js";
import { openDisplayPreview } from "./display.js";

const DOMAIN = "shoebox";
const UPLOAD_URL = "/api/shoebox/upload";
const PARALLEL_UPLOADS = 3;
const ELEMENTS = [
  "ha-top-app-bar-fixed", "ha-card", "ha-icon", "ha-icon-button", "ha-button", "ha-dialog",
  "ha-dialog-footer", "ha-input", "ha-dropdown", "ha-dropdown-item",
  "ha-alert", "ha-spinner",
];
const ASPECTS = [
  ["free", null], ["original", "original"], ["1:1", 1], ["4:3", 4 / 3], ["3:4", 3 / 4], ["16:9", 16 / 9],
  ["9:16", 9 / 16], ["640×800", 640 / 800],
];
const DOWNLOAD_URL = "/api/shoebox/download";
const TEXT_LIMIT = 256 * 1024;
const MARKDOWN = /\.(md|markdown)$/i;
// video types by extension, for asking the browser whether it plays them
const VIDEO_TYPES = {
  mp4: "video/mp4", m4v: "video/mp4", mov: "video/quicktime", webm: "video/webm", mkv: "video/x-matroska",
  ogv: "video/ogg", "3gp": "video/3gpp", "3g2": "video/3gpp2", ts: "video/mp2t", m2ts: "video/mp2t", mts: "video/mp2t",
  avi: "video/x-msvideo", wmv: "video/x-ms-wmv", mpg: "video/mpeg", mpeg: "video/mpeg", flv: "video/x-flv",
};
const VIDEO = new RegExp(`\\.(${Object.keys(VIDEO_TYPES).join("|")})$`, "i");
const AUDIO = /\.(mp3|m4a|aac|flac|ogg|oga|opus|wav)$/i;

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const base = (p) => String(p).split("/").pop();
const parent = (p) => (String(p).includes("/") ? String(p).slice(0, String(p).lastIndexOf("/")) : "");
const icon = (name, slot = "") => `<ha-icon ${slot ? `slot="${slot}"` : ""} icon="${name}"></ha-icon>`;
const STALE_MS = 25 * 60_000;
const VIEWS = [["auto", "mdi:alpha-a-box-outline"], ["grid", "mdi:grid"], ["list", "mdi:format-list-bulleted-square"]];
const VIEW_KEY = "shoebox-view";
// The view is remembered per browser, as in Home Assistant's media browser; storage may be off
const storedView = () => { try { return localStorage.getItem(VIEW_KEY) || "auto"; } catch { return "auto"; } };
const storeView = (v) => { try { localStorage.setItem(VIEW_KEY, v); } catch { /* not remembered */ } };
const iconButton = (name, label, attrs = "") =>
  `<ha-icon-button label="${esc(label)}" ${attrs}>${icon(name)}</ha-icon-button>`;
// other files open as text; one that is not text says so (checked here, on its first bytes)
const previewable = (it) => it.type === "file" && !VIDEO.test(it.name) && !AUDIO.test(it.name);
// A video opens when this browser says it may play its type ("maybe" is the usual answer, as the
// codecs inside are unknown); a file it then cannot decode shows a message in the player.
const canPlay = {};
const playable = (it) => {
  const ext = it.type === "file" && VIDEO.test(it.name) ? it.name.split(".").pop().toLowerCase() : "";
  if (!ext) return false;
  canPlay[ext] ??= document.createElement("video").canPlayType(VIDEO_TYPES[ext]) !== "";
  return canPlay[ext];
};
// the player's signed URL is used for every Range request while it plays and seeks
const VIDEO_SIGN_S = 4 * 3600;
const sizeText = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} kB` : `${(n / 1048576).toFixed(1)} MB`);

const STYLE = `
  :host { display: block; height: 100%; color: var(--primary-text-color); background: var(--primary-background-color);
    font-family: var(--ha-font-family-body, Roboto, sans-serif); -webkit-font-smoothing: var(--ha-font-smoothing, antialiased); }
  .page-title { font-size: inherit; margin: inherit; line-height: inherit; font-weight: inherit; }
  .content { padding: var(--ha-space-4, 16px); max-width: 1600px; margin: 0 auto; box-sizing: border-box; }
  :host([narrow]) .content { padding: var(--ha-space-2, 8px); }
  .crumbs { display: flex; flex-wrap: wrap; align-items: center; gap: 2px; margin: 0 0 var(--ha-space-4, 16px);
    font-size: var(--ha-font-size-l, 16px); color: var(--secondary-text-color); }
  .crumbs a { display: inline-flex; align-items: center; gap: 4px; color: var(--primary-color); text-decoration: none; cursor: pointer; padding: 4px 6px; border-radius: var(--ha-border-radius-sm, 4px); }
  .crumbs a:hover { background: var(--secondary-background-color); }
  .crumbs .here { color: var(--primary-text-color); padding: 4px 6px; font-weight: var(--ha-font-weight-medium, 500); }
  .crumbs .here.home { display: inline-flex; align-items: center; gap: 4px; }
  .crumbs ha-icon { --mdc-icon-size: 18px; display: flex; } /* no line box around the glyph: centred on the text */
  .count { margin-inline-start: auto; font-size: var(--ha-font-size-s, 12px); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(var(--mm-tile, 160px), 1fr)); gap: var(--ha-space-4, 16px); }
  :host([narrow]) .grid { --mm-tile: 140px; gap: var(--ha-space-2, 8px); }
  .tile { cursor: pointer; content-visibility: auto; contain-intrinsic-size: auto 220px; }
  .tile ha-card { overflow: hidden; height: 100%; transition: box-shadow 0.1s; }
  .tile.drop ha-card { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .thumb { position: relative; padding-bottom: 100%; background: var(--secondary-background-color); }
  .thumb img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
  .thumb ha-icon { position: absolute; inset: 0; margin: auto; width: 40%; height: 40%; display: flex;
    align-items: center; justify-content: center; --mdc-icon-size: 100%; color: var(--secondary-text-color); }
  .thumb ha-icon.folder { color: var(--primary-color); }
  .tile:hover .thumb img { filter: brightness(85%); }
  .label { display: flex; align-items: center; min-height: 48px; padding-inline-start: var(--ha-space-3, 12px); }
  .label .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--ha-font-size-m, 14px); }
  .list { display: flex; flex-direction: column; }
  .list .tile { contain-intrinsic-size: auto 56px; border-radius: var(--ha-border-radius-md, 8px); }
  .list .tile:hover { background: var(--secondary-background-color); }
  .row { display: grid; grid-template-columns: 40px 1fr auto; align-items: center; gap: var(--ha-space-3, 12px);
    min-height: 56px; padding-inline-start: var(--ha-space-2, 8px); }
  .row .pic { width: 40px; height: 40px; border-radius: var(--ha-border-radius-sm, 4px); overflow: hidden;
    display: flex; align-items: center; justify-content: center; color: var(--secondary-text-color); }
  .row .pic img { width: 100%; height: 100%; object-fit: cover; }
  .row .pic ha-icon.folder { color: var(--primary-color); }
  .row .text { min-width: 0; }
  .row .name, .row .sub { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .row .sub { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); }
  .label .sub { display: block; color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .label .text { flex: 1; min-width: 0; }
  .label .text .name { display: block; }
  #searchbar { display: flex; gap: var(--ha-space-2, 8px); align-items: center; padding: var(--ha-space-2, 8px) var(--ha-space-4, 16px);
    border-bottom: 1px solid var(--divider-color); background: var(--primary-background-color); position: sticky; top: 0; z-index: 2; }
  #searchbar[hidden] { display: none; }
  #searchbar ha-input { flex: 1; }
  ha-dropdown-item.on { color: var(--primary-color); }
  .empty { padding: var(--ha-space-8, 32px) var(--ha-space-4, 16px); text-align: center; color: var(--secondary-text-color); }
  .center { display: flex; justify-content: center; padding: var(--ha-space-8, 32px); }
  #drop { position: fixed; inset: 0; z-index: 5; display: none; align-items: flex-end; justify-content: center; pointer-events: none;
    background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.08); box-shadow: inset 0 0 0 3px var(--primary-color); }
  #drop.on { display: flex; }
  #drop div { margin-bottom: calc(var(--ha-space-6, 24px) + var(--safe-area-inset-bottom, 0px)); padding: 12px 20px; border-radius: var(--ha-border-radius-pill, 999px);
    background: var(--primary-color); color: var(--text-primary-color); font-weight: var(--ha-font-weight-medium, 500); box-shadow: var(--ha-box-shadow-m, 0 2px 6px rgba(0,0,0,.3)); }
  #uploads { position: fixed; z-index: 4; right: var(--ha-space-4, 16px); bottom: calc(var(--ha-space-4, 16px) + var(--safe-area-inset-bottom, 0px)); width: 360px; max-width: calc(100vw - 32px); }
  :host([narrow]) #uploads { right: 8px; left: 8px; width: auto; max-width: none; }
  #uploads ha-card { max-height: 50vh; display: flex; flex-direction: column; }
  .up-head { display: flex; align-items: center; padding: 4px 4px 4px 16px; font-weight: var(--ha-font-weight-medium, 500); border-bottom: 1px solid var(--divider-color); }
  .up-head span { flex: 1; }
  .up-list { overflow: auto; padding: 4px 0; }
  .up { display: grid; grid-template-columns: 1fr auto; gap: 2px 8px; padding: 6px 16px; font-size: var(--ha-font-size-s, 12px); align-items: center; }
  .up .n { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .up ha-icon { --mdc-icon-size: 18px; }
  .up .ok { color: var(--success-color, #43a047); } .up .bad { color: var(--error-color, #db4437); }
  .bar { grid-column: 1 / -1; height: 4px; border-radius: 2px; background: var(--divider-color); overflow: hidden; }
  .bar i { display: block; height: 100%; width: 0; background: var(--primary-color); transition: width 0.2s; }
  .up .err { grid-column: 1 / -1; color: var(--error-color, #db4437); }
  /* try on a display */
  .display { display: grid; grid-template-columns: minmax(260px, 1fr) minmax(0, 1.6fr); gap: var(--ha-space-6, 24px); align-items: start; }
  :host([narrow]) .display { grid-template-columns: 1fr; }
  .display-out { position: sticky; top: 0; }
  :host([narrow]) .display-out { position: static; }
  .display-preview { display: flex; align-items: center; justify-content: center; min-height: 200px; border-radius: var(--ha-border-radius-md, 8px);
    background: var(--secondary-background-color); overflow: hidden; }
  .display-preview img { display: block; max-width: 100%; max-height: 60vh; image-rendering: pixelated; }
  .display-meta { margin: var(--ha-space-2, 8px) 0 var(--ha-space-4, 16px); color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); }
  .display-params-label { font-weight: var(--ha-font-weight-medium, 500); margin-bottom: var(--ha-space-1, 4px); }
  .display-params { display: flex; align-items: center; gap: var(--ha-space-2, 8px); }
  .display-params code { flex: 1; min-width: 0; overflow-wrap: anywhere; padding: 6px 8px; border-radius: var(--ha-border-radius-sm, 4px);
    background: var(--secondary-background-color); font-family: var(--ha-font-family-code, monospace); font-size: 0.9em; user-select: all; }
  /* dialogs */
  .dlg-text { margin: 0; color: var(--primary-text-color); }
  .folders { max-height: 50vh; overflow: auto; margin-top: var(--ha-space-2, 8px); }
  .folder-row { display: flex; align-items: center; gap: 12px; padding: 10px 12px; border-radius: var(--ha-border-radius-md, 8px); cursor: pointer; }
  .folder-row:hover { background: var(--secondary-background-color); }
  .tile:focus-visible, .folder-row:focus-visible, .crumbs a:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .folder-row.sel { background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.15); color: var(--primary-color); }
  .folder-row[disabled] { opacity: 0.4; pointer-events: none; }
  .viewer { display: flex; align-items: center; justify-content: center; min-height: 40vh; position: relative; }
  .viewer img { max-width: 100%; max-height: 70vh; display: block; border-radius: var(--ha-border-radius-sm, 4px); }
  .viewer .nav { position: absolute; top: 50%; transform: translateY(-50%); background: rgba(var(--rgb-card-background-color, 255, 255, 255), 0.6); border-radius: 50%; }
  .viewer .prev { left: 0; } .viewer .next { right: 0; }
  .meta { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); margin-top: var(--ha-space-2, 8px); text-align: center; overflow-wrap: anywhere; }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin: var(--ha-space-3, 12px) 0; align-items: center; }
  .chips .lbl { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); margin-inline-end: 4px; }
  ha-input { display: block; }
  video.player { display: block; width: 100%; max-height: 70vh; background: #000; border-radius: var(--ha-border-radius-md, 8px); }
  pre.text { margin: 0; padding: var(--ha-space-3, 12px); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 70vh; overflow: auto;
    font-family: var(--ha-font-family-code, monospace); font-size: var(--ha-font-size-s, 12px); background: var(--secondary-background-color);
    border-radius: var(--ha-border-radius-sm, 4px); }
  [hidden] { display: none !important; }
`;

class ShoeboxPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._folder = "";
    this._items = [];
    this._view = storedView();
    this._searchOpen = false;
    this._query = ""; // a search shown instead of the folder
    this._more = false; // the search found more than it shows
    this._uploads = [];
    this._dragDepth = 0;
    this.shadowRoot.addEventListener("click", (e) => this._click(e));
    // Tiles, breadcrumbs and folder rows are not buttons: Enter and Space work them like a click
    this.shadowRoot.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === " ") && e.target.matches?.(".tile, .folder-row, .crumbs a")) {
        e.preventDefault();
        e.target.click();
      }
    });
    // a picture that cannot be shown (file gone, unreadable): an icon instead of the browser's broken image
    this.shadowRoot.addEventListener("error", (e) => {
      const img = e.target;
      if (img?.tagName !== "IMG" || img.closest?.("shoebox-crop")) return;
      const ic = document.createElement("ha-icon");
      ic.icon = "mdi:image-broken-variant";
      ic.className = img.className;
      ic.title = img.title;
      img.replaceWith(ic);
    }, true);
  }

  // Thumbnail URLs are signed for an hour and reused for half of that: list the folder again
  // before the ones not loaded yet (they load lazily, on scrolling) expire.
  connectedCallback() {
    clearInterval(this._staleTimer);
    this._staleTimer = setInterval(() => {
      if (this._loadedAt && Date.now() - this._loadedAt > STALE_MS && !document.hidden) this._reload();
    }, 60_000);
  }

  disconnectedCallback() { clearInterval(this._staleTimer); }

  // ------------------------------------------------------------------ properties set by HA

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._start();
    else if (this._lang !== (hass.locale?.language || hass.language)) {
      this._renderBar();
      this._renderUploads();
    }
  }

  get hass() { return this._hass; }

  set narrow(v) {
    this._narrow = !!v;
    this.toggleAttribute("narrow", this._narrow);
    const bar = this.shadowRoot.querySelector("ha-top-app-bar-fixed");
    if (bar) bar.narrow = this._narrow;
  }

  set route(route) {
    this._route = route;
    if (this._ready) this._applyRoute();
  }


  // ------------------------------------------------------------------ start, shell, routing

  async _start() {
    // HA loads its elements lazily; wait for those used here (they are normally there within moments)
    await Promise.race([
      Promise.all(ELEMENTS.map((n) => customElements.whenDefined(n))),
      new Promise((r) => setTimeout(r, 5000)),
    ]);
    this._renderShell();
    this._bindDrop();
    this._ready = true;
    this._applyRoute();
  }

  _renderShell() {
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>
      <ha-top-app-bar-fixed></ha-top-app-bar-fixed>
      <input type="file" id="picker" multiple accept="image/*,video/*,audio/*" hidden>
      <div id="drop"><div></div></div>
      <div id="uploads" hidden></div>`;
    this.shadowRoot.getElementById("picker").addEventListener("change", (e) => {
      this._upload([...e.target.files], this._folder);
      e.target.value = "";
    });
    this._renderBar();
  }

  // The top bar and the content, in the user's language. Rebuilt when the language changes;
  // open dialogs and the upload list are siblings, so they stay.
  _renderBar() {
    this.t = translator(this._hass);
    this._lang = this._hass.locale?.language || this._hass.language;
    const t = this.t;
    const bar = this.shadowRoot.querySelector("ha-top-app-bar-fixed");
    bar.innerHTML = `
        <h1 class="page-title" slot="title">${esc(t("title"))}</h1>
        ${iconButton("mdi:folder-plus-outline", t("new_folder"), 'slot="actionItems" data-act="new-folder" class="files-only"')}
        ${iconButton("mdi:upload", t("upload"), 'slot="actionItems" data-act="upload" class="files-only"')}
        ${iconButton("mdi:refresh", t("refresh"), 'slot="actionItems" data-act="refresh"')}
        <ha-dropdown slot="actionItems" placement="bottom-end" id="settings-menu">
          ${iconButton("mdi:dots-vertical", t("menu"), 'slot="trigger"')}
          <ha-dropdown-item value="search" id="search-item" class="${this._searchOpen ? "on" : ""}">${icon("mdi:magnify", "icon")}${esc(t("search"))}</ha-dropdown-item>
          <wa-divider></wa-divider>
          ${VIEWS.map(([v, ic]) => `<ha-dropdown-item value="view-${v}" class="${v === this._view ? "on" : ""}">${icon(ic, "icon")}${esc(t(`view_${v}`))}</ha-dropdown-item>`).join("")}
          <wa-divider></wa-divider>
          <ha-dropdown-item value="settings">${icon("mdi:cog-outline", "icon")}${esc(t("rotations_and_settings"))}</ha-dropdown-item>
        </ha-dropdown>
        <div id="searchbar" ${this._searchOpen ? "" : "hidden"}>
          <ha-input id="search-input" type="search" with-clear label="${esc(t("search"))}"></ha-input>
          <ha-button id="search-go" appearance="filled">${esc(t("search"))}</ha-button>
        </div>
        <div class="content" id="content"></div>`;
    bar.narrow = !!this._narrow;
    this.shadowRoot.getElementById("settings-menu").addEventListener("wa-select", (e) => {
      const v = e.detail?.item?.value || "";
      if (v === "settings") this._openSettings();
      else if (v === "search") this._toggleSearch();
      else if (v.startsWith("view-")) this._setView(v.slice(5));
    });
    const input = this.shadowRoot.getElementById("search-input");
    input.value = this._query || "";
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); this._submitSearch(); } });
    // the clear button (×) empties the field: show the folder again
    input.addEventListener("input", () => { if (!input.value && this._query) this._submitSearch(); });
    this.shadowRoot.getElementById("search-go").addEventListener("click", () => this._submitSearch());
    if (this._ready) this._applyRoute(true);
  }

  _applyRoute(force = false) {
    const path = (this._route?.path || "").replace(/^\/+/, "");
    let folder = "";
    try {
      if (path.startsWith("folder/")) folder = path.slice(7).split("/").map(decodeURIComponent).join("/");
    } catch {
      folder = ""; // a malformed address: the top level
    }
    // With one chosen media folder, the top level is that folder, as in Home Assistant's media browser
    if (!folder && this._single) folder = this._single;
    if (!force && folder === this._folder && this._loadedOnce) return;
    if (folder !== this._folder) this._clearSearch();
    this._setFolder(folder);
    this._loadedOnce = true;
    this._loadFolder();
  }

  _setFolder(folder) {
    this._folder = folder;
    // the top level lists the media folders: uploads and new folders go into one of them
    this.shadowRoot.querySelectorAll(".files-only").forEach((el) => { el.hidden = !folder; });
  }

  // The chosen media folders come with every listing: remember whether there is only one
  _learnFolders(titles) {
    const ids = Object.keys(titles || {});
    this._single = ids.length === 1 ? ids[0] : null;
  }

  _navigate(folder = "") {
    const prefix = this._route?.prefix || "/shoebox";
    let path = prefix;
    if (folder && folder === this._single) folder = ""; // the top level is that folder
    if (folder) path += "/folder/" + folder.split("/").map(encodeURIComponent).join("/");
    history.pushState(null, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  // ------------------------------------------------------------------ backend

  _ws(type, data = {}) { return this._hass.callWS({ type: `${DOMAIN}/${type}`, ...data }); }

  async _action(service, data) {
    const r = await this._hass.callWS({ type: "call_service", domain: DOMAIN, service, service_data: data, return_response: true });
    return r?.response;
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  _error(err) { this._toast(this.t("error", { message: err?.message || err?.body?.message || String(err) })); }

  // ------------------------------------------------------------------ clicks

  _click(e) {
    const path = e.composedPath();
    const el = (sel) => path.find((n) => n instanceof Element && n.matches?.(sel));
    if (el("ha-dropdown")) return; // menus handle their own selection
    const act = el("[data-act]");
    if (act) {
      const a = act.dataset.act;
      if (a === "upload") this.shadowRoot.getElementById("picker").click();
      else if (a === "new-folder") this._newFolder();
      else if (a === "refresh") this._reload();
      else if (a === "crumb") this._navigate(act.dataset.path);
      else if (a === "close-uploads") this._closeUploads();
      return;
    }
    const tile = el(".tile");
    if (tile) {
      const item = this._items[Number(tile.dataset.i)];
      if (item.type === "folder") this._navigate(item.path);
      else if (item.type === "image") this._openViewer(item);
      else if (playable(item)) this._openVideo(item);
      else if (previewable(item)) this._openText(item);
    }
  }

  _open(item) {
    if (item.type === "folder") this._navigate(item.path);
    else if (item.type === "image") this._openViewer(item);
    else if (playable(item)) this._openVideo(item);
    else this._openText(item);
  }

  _menu(e, item) {
    const v = e.detail?.item?.value;
    if (v === "open") this._open(item);
    else if (v === "download") this._download(item);
    else if (v === "display") openDisplayPreview(this, item);
    else if (v === "rename") this._rename(item);
    else if (v === "move") this._move(item);
    else if (v === "delete") this._delete(item);
  }

  // ------------------------------------------------------------------ files

  _reload() { return this._query ? this._runSearch() : this._loadFolder(); }

  _setView(view) {
    this._view = view;
    storeView(view);
    this.shadowRoot.querySelectorAll('#settings-menu ha-dropdown-item[value^="view-"]').forEach((el) => {
      el.classList.toggle("on", el.value === `view-${view}`);
    });
    this._renderFolder();
  }

  // Search, like Home Assistant's media browser: names in this folder and every folder below it
  _toggleSearch() {
    this._searchOpen = !this._searchOpen;
    const bar = this.shadowRoot.getElementById("searchbar");
    bar.hidden = !this._searchOpen;
    this.shadowRoot.getElementById("search-item")?.classList.toggle("on", this._searchOpen);
    if (this._searchOpen) requestAnimationFrame(() => this.shadowRoot.getElementById("search-input")?.focus());
    else if (this._query) { this._clearSearch(); this._loadFolder(); }
  }

  _clearSearch() {
    this._query = "";
    this._more = false;
    const input = this.shadowRoot?.getElementById("search-input");
    if (input) input.value = "";
  }

  _submitSearch() {
    const query = (this.shadowRoot.getElementById("search-input").value || "").trim();
    if (!query) { this._clearSearch(); this._loadFolder(); return; }
    this._query = query;
    this._runSearch();
  }

  async _runSearch() {
    const content = this.shadowRoot.getElementById("content");
    content.innerHTML = `<div class="center"><ha-spinner></ha-spinner></div>`;
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1);
    try {
      const r = await this._ws("search", { path: this._folder, query: this._query });
      if (seq !== this._loadSeq) return;
      this._loadedAt = Date.now();
      this._items = r.items;
      this._titles = r.titles;
      this._learnFolders(r.titles);
      this._more = r.more;
      this._shownFolder = null; // the folder itself is not shown
      this._renderFolder();
    } catch (err) {
      if (seq !== this._loadSeq) return;
      content.innerHTML = `<ha-alert alert-type="error">${esc(err.message || err)}</ha-alert>`;
    }
  }

  async _loadFolder() {
    const content = this.shadowRoot.getElementById("content");
    if (!this._items.length || this._shownFolder !== this._folder) content.innerHTML = `<div class="center"><ha-spinner></ha-spinner></div>`;
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1);
    try {
      const r = await this._ws("browse", { path: this._folder });
      if (seq !== this._loadSeq) return; // a newer listing was asked for meanwhile
      this._learnFolders(r.titles);
      if (!this._folder && this._single) { // only now known: open that folder instead
        this._setFolder(this._single);
        return this._loadFolder();
      }
      this._loadedAt = Date.now();
      this._items = r.items;
      this._titles = r.titles;
      this._shownFolder = r.path;
      this._renderFolder();
    } catch (err) {
      if (seq !== this._loadSeq) return;
      this.shadowRoot.querySelectorAll(".files-only").forEach((el) => { el.hidden = true; });
      content.innerHTML = `<ha-alert alert-type="error">${esc(err.message || err)}</ha-alert>
        <div class="crumbs"><a data-act="crumb" data-path="" tabindex="0" role="link">${icon("mdi:folder-home")}${esc(this.t("media"))}</a></div>`;
    }
  }

  // A path as Home Assistant's media browser names it: the media folder by its directory's name
  _shown(path) {
    const [first, ...rest] = String(path).split("/");
    const name = this._single && first === this._single ? this.t("media") : this._titles?.[first] ?? first;
    return [name, ...rest].join("/");
  }

  _renderFolder() {
    const t = this.t;
    const parts = this._folder ? this._folder.split("/") : [];
    // with one media folder, it is the top: "Media" stands for it, and it gets no step of its own
    const skip = this._single && parts[0] === this._single ? 1 : 0;
    const home = `${icon("mdi:folder-home-outline")}${esc(t("media"))}`;
    const crumbs = [parts.length > skip
      ? `<a data-act="crumb" data-path="" tabindex="0" role="link">${home}</a>`
      : `<span class="here home">${home}</span>`];
    parts.forEach((p, i) => {
      if (i < skip) return;
      const path = parts.slice(0, i + 1).join("/");
      crumbs.push(icon("mdi:chevron-right"));
      const name = i === 0 ? this._shown(p) : p;
      crumbs.push(i === parts.length - 1 ? `<span class="here">${esc(name)}</span>` : `<a data-act="crumb" data-path="${esc(path)}" tabindex="0" role="link">${esc(name)}</a>`);
    });
    const searching = !!this._query;
    // as Home Assistant's media browser: "Search <the folder>"
    const here = parts.length > skip ? (parts.length === 1 ? this._shown(parts[0]) : parts[parts.length - 1]) : t("media");
    const input = this.shadowRoot.getElementById("search-input");
    if (input) input.label = t("search_in", { folder: here });
    // the media folders themselves cannot be renamed, moved or deleted
    const top = !this._folder && !searching;
    // auto: a grid where there are pictures to see, a list for documents and folders
    const view = this._view === "auto" ? (this._items.some((i) => i.type === "image") ? "grid" : "list") : this._view;
    const lang = this._lang || undefined;
    const sub = (it) => searching
      ? this._shown(parent(it.path)) // where the result is
      : [it.type !== "folder" ? sizeText(it.size) : "", it.modified ? new Date(it.modified * 1000).toLocaleDateString(lang) : ""].filter(Boolean).join(" · ");
    const tiles = this._items.map((it, i) => {
      let thumb;
      if (it.type === "folder") thumb = `<ha-icon class="folder" icon="mdi:folder"></ha-icon>`;
      else if (it.type === "image") thumb = `<img loading="lazy" decoding="async" alt="" src="${esc(it.thumb)}">`;
      else thumb = `<ha-icon icon="${VIDEO.test(it.name) ? "mdi:file-video-outline" : AUDIO.test(it.name) ? "mdi:file-music-outline" : "mdi:file-outline"}"></ha-icon>`;
      const attrs = `class="tile" data-i="${i}" tabindex="0" role="button" aria-label="${esc(it.name)}" ${it.type === "folder" ? `data-folder="${esc(it.path)}"` : ""} title="${esc(it.name)}${it.type !== "folder" ? ` · ${sizeText(it.size)}` : ""}"`;
      const name = `<span class="text"><span class="name">${esc(it.name)}</span>${view === "list" || searching ? `<span class="sub">${esc(sub(it))}</span>` : ""}</span>`;
      const menu = top ? "" : this._itemMenu(it, i);
      if (view === "list") return `<div ${attrs}><div class="row"><div class="pic">${thumb}</div>${name}${menu}</div></div>`;
      return `<div ${attrs}>
        <ha-card outlined><div class="thumb">${thumb}</div>
          <div class="label">${name}${menu}</div></ha-card></div>`;
    });
    const count = searching ? t(this._more ? "results_more" : "results", { count: this._items.length }) : t("items", { count: this._items.length });
    const empty = searching ? t("no_results", { query: this._query }) : t("empty");
    const content = this.shadowRoot.getElementById("content");
    content.innerHTML = `<div class="crumbs">${crumbs.join("")}<span class="count">${esc(count)}</span></div>
      ${this._items.length ? `<div class="${view}">${tiles.join("")}</div>` : `<ha-card outlined><div class="empty">${icon(searching ? "mdi:magnify" : "mdi:image-plus-outline")}<p>${esc(empty)}</p></div></ha-card>`}`;
    content.querySelectorAll("ha-dropdown").forEach((dd) => {
      dd.addEventListener("wa-select", (e) => this._menu(e, this._items[Number(dd.dataset.i)]));
    });
  }

  _itemMenu(it, i) {
    const t = this.t;
    return `<ha-dropdown data-i="${i}" placement="bottom-end">
              ${iconButton("mdi:dots-vertical", t("menu"), 'slot="trigger"')}
              ${it.type !== "file" || previewable(it) || playable(it) ? `<ha-dropdown-item value="open">${icon(it.type === "folder" ? "mdi:folder-open-outline" : it.type === "image" ? "mdi:image-outline" : playable(it) ? "mdi:play-circle-outline" : "mdi:text-box-outline", "icon")}${esc(t("open"))}</ha-dropdown-item>` : ""}
              ${it.type === "image" ? `<ha-dropdown-item value="display">${icon("mdi:monitor-eye", "icon")}${esc(t("display_try"))}</ha-dropdown-item>` : ""}
              ${it.type !== "folder" ? `<ha-dropdown-item value="download">${icon("mdi:download-outline", "icon")}${esc(t("download"))}</ha-dropdown-item>` : ""}
              <ha-dropdown-item value="rename">${icon("mdi:rename-outline", "icon")}${esc(t("rename"))}</ha-dropdown-item>
              <ha-dropdown-item value="move">${icon("mdi:folder-move-outline", "icon")}${esc(t("move"))}</ha-dropdown-item>
              <ha-dropdown-item value="delete" variant="danger">${icon("mdi:delete-outline", "icon")}${esc(t("delete"))}</ha-dropdown-item>
            </ha-dropdown>`;
  }

  _newFolder() {
    const t = this.t;
    this._prompt(t("new_folder"), t("folder_name"), "", t("create"), async (name) => {
      const path = this._folder ? `${this._folder}/${name}` : name;
      await this._action("create_folder", { path });
      await this._reload();
    });
  }

  _rename(item, after) {
    const t = this.t;
    this._prompt(t("rename"), t("new_name"), item.name, t("rename"), async (name) => {
      if (name === item.name) return;
      const r = await this._action("rename", { path: item.path, name });
      await this._reload();
      after?.(r?.path);
    }, item.type !== "folder");
  }

  async _move(item, after) {
    const t = this.t;
    let folders;
    try { folders = (await this._ws("folders")).folders; } catch (err) { this._error(err); return; }
    const all = folders; // the top level only lists the media folders: nothing can go there
    const from = parent(item.path);
    let selected = null;
    const rows = (filter) => all
      .filter((f) => !filter || this._shown(f).toLowerCase().includes(filter.toLowerCase()))
      .map((f) => {
        const off = f === from || (item.type === "folder" && (f === item.path || f.startsWith(item.path + "/")));
        return `<div class="folder-row ${f === selected ? "sel" : ""}" data-f="${esc(f)}" ${off ? "disabled" : 'tabindex="0" role="option"'} aria-selected="${f === selected}">
          ${icon(f.includes("/") ? "mdi:folder-outline" : "mdi:folder-home-outline")}<span>${esc(this._shown(f))}</span></div>`;
      }).join("");
    const dlg = this._dialog({
      title: t("move_title", { name: item.name }),
      body: `<ha-input with-clear label="${esc(t("filter_folders"))}" id="filter"></ha-input><div class="folders">${rows("")}</div>`,
      primary: t("move_to"),
      onPrimary: async () => {
        if (selected === null) throw new Error(t("choose_folder"));
        await this._action("move", { path: item.path, to: selected });
        await this._reload();
        after?.(selected ? `${selected}/${item.name}` : item.name);
        return true;
      },
    });
    const list = dlg.querySelector(".folders");
    dlg.querySelector("#filter").addEventListener("input", (e) => { list.innerHTML = rows(e.target.value || ""); });
    list.addEventListener("click", (e) => {
      const row = e.target.closest(".folder-row");
      if (!row) return;
      selected = row.dataset.f;
      list.querySelectorAll(".folder-row").forEach((r) => {
        r.classList.toggle("sel", r === row);
        r.setAttribute("aria-selected", String(r === row));
      });
    });
  }

  _delete(item, after) {
    const t = this.t;
    this._dialog({
      title: t("delete_title", { name: item.name }),
      type: "alert",
      width: "small",
      body: `<p class="dlg-text">${esc(item.type === "folder" ? t("delete_folder") : t("delete_file"))}</p>`,
      primary: t("delete"),
      danger: true,
      onPrimary: async () => {
        await this._action("delete", { path: item.path });
        await this._reload();
        after?.();
        return true;
      },
    });
  }

  // ------------------------------------------------------------------ dialogs (ha-dialog)

  // A dialog in HA's style. onPrimary returns false to stay open; errors are shown in the dialog.
  _dialog({ title, body, primary, danger = false, onPrimary, width = "medium", type = "standard", header = "", footer = true, onClose }) {
    const t = this.t;
    const dlg = document.createElement("ha-dialog");
    dlg.headerTitle = title;
    dlg.setAttribute("width", width);
    dlg.type = type;
    dlg.innerHTML = `${header}<ha-alert alert-type="error" class="dlg-error" hidden></ha-alert>${body}
      ${footer ? `<ha-dialog-footer slot="footer">
        <ha-button slot="secondaryAction" appearance="plain" data-dlg="cancel">${esc(t("cancel"))}</ha-button>
        ${primary ? `<ha-button slot="primaryAction" ${danger ? 'variant="danger"' : ""} data-dlg="ok">${esc(primary)}</ha-button>` : ""}
      </ha-dialog-footer>` : ""}`;
    const close = () => { dlg.open = false; };
    dlg.addEventListener("closed", (e) => { if (e.target === dlg) { dlg.remove(); onClose?.(); } });
    const ok = async () => {
      const btn = dlg.querySelector('[data-dlg="ok"]');
      if (btn?.loading) return;
      const errBox = dlg.querySelector(".dlg-error");
      errBox.hidden = true;
      if (btn) btn.loading = true;
      try {
        if ((await onPrimary?.()) !== false) close();
      } catch (err) {
        errBox.textContent = err?.message || String(err);
        errBox.hidden = false;
      } finally {
        if (btn) btn.loading = false;
      }
    };
    dlg.addEventListener("click", (e) => {
      const b = e.target.closest?.("[data-dlg]");
      if (b?.dataset.dlg === "cancel") close();
      else if (b?.dataset.dlg === "ok") ok();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target.closest?.("ha-input") && dlg.querySelector('[data-dlg="ok"]')) { e.preventDefault(); ok(); }
    });
    dlg.close = close;
    dlg.submit = ok;
    this.shadowRoot.appendChild(dlg);
    requestAnimationFrame(() => { dlg.open = true; });
    return dlg;
  }

  _prompt(title, label, value, primary, onValue, selectStem = false) {
    const dlg = this._dialog({
      title,
      width: "small",
      body: `<ha-input autofocus label="${esc(label)}" id="value"></ha-input>`,
      primary,
      onPrimary: async () => {
        const v = String(dlg.querySelector("#value").value || "").trim();
        if (!v) return false;
        await onValue(v);
        return true;
      },
    });
    const input = dlg.querySelector("#value");
    input.value = value;
    if (selectStem && value.includes(".")) {
      dlg.addEventListener("after-show", () => {
        const native = input.shadowRoot?.querySelector("wa-input")?.shadowRoot?.querySelector("input")
          || input.shadowRoot?.querySelector("input");
        native?.setSelectionRange?.(0, value.lastIndexOf("."));
      });
    }
  }

  // ------------------------------------------------------------------ viewer and editor

  async _openViewer(item) {
    const t = this.t;
    const images = () => this._items.filter((i) => i.type === "image");
    let current = item;
    let info = null;
    let cropMode = false;
    let aspect = null;
    const header = `
      ${iconButton("mdi:monitor-eye", t("display_try"), 'slot="headerActionItems" data-v="display"')}
      ${iconButton("mdi:image-edit-outline", t("edit"), 'slot="headerActionItems" data-v="edit" class="ed"')}
      <ha-dropdown slot="headerActionItems" placement="bottom-end" id="more">
        ${iconButton("mdi:dots-vertical", t("menu"), 'slot="trigger"')}
        <ha-dropdown-item value="download">${icon("mdi:download-outline", "icon")}${esc(t("download"))}</ha-dropdown-item>
        <ha-dropdown-item value="rename">${icon("mdi:rename-outline", "icon")}${esc(t("rename"))}</ha-dropdown-item>
        <ha-dropdown-item value="move">${icon("mdi:folder-move-outline", "icon")}${esc(t("move"))}</ha-dropdown-item>
        <ha-dropdown-item value="delete" variant="danger">${icon("mdi:delete-outline", "icon")}${esc(t("delete"))}</ha-dropdown-item>
      </ha-dropdown>`;
    const dlg = this._dialog({ title: item.name, width: "large", header, body: `<div id="body"></div>`, footer: false });
    const body = dlg.querySelector("#body");

    const setButtons = () => {
      dlg.querySelectorAll(".ed").forEach((b) => { b.disabled = !info?.editable || cropMode; });
    };
    let loadSeq = 0;
    let busy = false; // a save or a turn is running
    const load = async (it) => {
      const seq = ++loadSeq;
      current = it;
      info = null;
      dlg.headerTitle = it.name;
      cropMode = false;
      dlg.querySelector(".crop-footer")?.remove();
      setButtons();
      body.innerHTML = `<div class="center"><ha-spinner></ha-spinner></div>`;
      let got;
      try {
        got = await this._ws("info", { path: it.path });
      } catch (err) {
        if (seq === loadSeq) body.innerHTML = `<ha-alert alert-type="error">${esc(err.message)}</ha-alert>`;
        return;
      }
      if (seq !== loadSeq) return; // the user went on to another picture
      info = got;
      showView();
    };
    const showView = () => {
      cropMode = false;
      dlg.querySelector(".crop-footer")?.remove();
      setButtons();
      const list = images();
      const idx = list.findIndex((i) => i.path === current.path);
      body.innerHTML = `<div class="viewer">
          <img alt="${esc(current.name)}" src="${esc(info.view)}">
          ${idx > 0 ? iconButton("mdi:chevron-left", t("previous"), 'class="nav prev" data-v="prev"') : ""}
          ${idx >= 0 && idx < list.length - 1 ? iconButton("mdi:chevron-right", t("next"), 'class="nav next" data-v="next"') : ""}
        </div>
        <div class="meta">${esc(this._shown(current.path))} · ${info.width} × ${info.height} · ${esc(info.format || "")}${current.size ? ` · ${sizeText(current.size)}` : ""}</div>`;
    };
    const aspectLabel = (k) => (k === "free" ? t("free") : k === "original" ? t("original") : k);
    const showCrop = () => {
      cropMode = true;
      setButtons();
      aspect = null;
      // the turn and the crop are made here and saved together; Cancel drops both
      body.innerHTML = `<shoebox-crop><div slot="controls">
          <div class="chips"><span class="lbl">${esc(t("rotate"))}</span>
            <ha-button size="s" appearance="plain" data-v="turn-left">${icon("mdi:rotate-left", "start")}${esc(t("rotate_left"))}</ha-button>
            <ha-button size="s" appearance="plain" data-v="turn-right">${icon("mdi:rotate-right", "start")}${esc(t("rotate_right"))}</ha-button>
          </div>
          <div class="chips"><span class="lbl">${esc(t("aspect"))}</span>
            <ha-dropdown placement="bottom-start" id="aspect">
              <ha-button slot="trigger" size="s" appearance="plain">${icon("mdi:aspect-ratio", "start")}<span id="aspect-label">${esc(aspectLabel("free"))}</span>${icon("mdi:menu-down", "end")}</ha-button>
              ${ASPECTS.map(([k]) => `<ha-dropdown-item value="${k}">${esc(aspectLabel(k))}</ha-dropdown-item>`).join("")}
            </ha-dropdown>
          </div>
        </div></shoebox-crop>`;
      const footer = document.createElement("ha-dialog-footer");
      footer.slot = "footer";
      footer.className = "crop-footer";
      footer.innerHTML = `
          <ha-button slot="secondaryAction" appearance="plain" data-v="reset" title="${esc(t("reset_hint"))}">${icon("mdi:restore", "start")}${esc(t("reset"))}</ha-button>
          <ha-button slot="secondaryAction" appearance="plain" data-v="cancel-crop">${esc(t("cancel"))}</ha-button>
          <ha-button slot="primaryAction" data-v="save-crop">${esc(t("save"))}</ha-button>`;
      dlg.appendChild(footer);
      const crop = body.querySelector("shoebox-crop");
      body.querySelector("#aspect").addEventListener("wa-select", (e) => {
        const key = e.detail?.item?.value;
        if (!key) return;
        body.querySelector("#aspect-label").textContent = aspectLabel(key);
        aspect = ASPECTS.find(([k]) => k === key)[1];
        crop.aspect = aspect;
      });
      crop.label = t("preview");
      crop.keyLabel = t("crop_keys");
      crop.src = info.base;
      crop.box = info.crop;
    };
    const save = async (data) => {
      const button = dlg.querySelector('[data-v="save-crop"]');
      if (button) button.loading = true;
      try {
        info = await this._ws("edit", { path: current.path, ...data });
        showView();
        this._refreshThumb();
      } catch (err) {
        this._error(err);
      } finally {
        if (button) button.loading = false;
      }
    };

    dlg.addEventListener("click", async (e) => {
      const b = e.composedPath().find((n) => n instanceof Element && n.dataset?.v);
      if (!b || b.disabled || busy) return;
      const v = b.dataset.v;
      const list = images();
      const idx = list.findIndex((i) => i.path === current.path);
      if (v === "edit") showCrop();
      else if (v === "display") openDisplayPreview(this, { ...current, type: "image" });
      else if (v === "turn-left" || v === "turn-right") {
        busy = true;
        try { await body.querySelector("shoebox-crop").rotate(v === "turn-left" ? -90 : 90); } finally { busy = false; }
      }
      else if (v === "cancel-crop") showView();
      else if (v === "prev" && idx > 0) load(list[idx - 1]);
      else if (v === "next" && idx < list.length - 1) load(list[idx + 1]);
      else if (v === "reset") body.querySelector("shoebox-crop").box = null; // saved with Save, like the turn
      else if (v === "save-crop") {
        const crop = body.querySelector("shoebox-crop");
        const box = crop.box;
        const whole = !box || (box[0] < 0.001 && box[1] < 0.001 && box[2] > 0.999 && box[3] > 0.999);
        busy = true; // a second click while saving would turn the picture twice
        try { await save({ rotate: crop.turn, crop: whole ? null : box.map((x) => Math.min(Math.max(x, 0), 1)) }); } finally { busy = false; }
      }
    });
    // Escape in the editor goes back to the picture (dropping the turn and crop), not out of the viewer
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && cropMode && !busy) {
        e.preventDefault();
        e.stopPropagation();
        showView();
      }
    }, true);
    dlg.addEventListener("keydown", (e) => {
      if (cropMode || busy || e.target.closest?.("ha-input")) return;
      const list = images();
      const idx = list.findIndex((i) => i.path === current.path);
      if (e.key === "ArrowLeft" && idx > 0) load(list[idx - 1]);
      if (e.key === "ArrowRight" && idx >= 0 && idx < list.length - 1) load(list[idx + 1]);
    });
    dlg.querySelector("#more").addEventListener("wa-select", (e) => {
      const v = e.detail?.item?.value;
      const it = { ...current, type: "image" };
      if (v === "download") this._download(it);
      else if (v === "rename") this._rename(it, (p) => p && load({ ...current, path: p, name: base(p) }));
      else if (v === "move") this._move(it, () => dlg.close());
      else if (v === "delete") this._delete(it, () => dlg.close());
    });
    load(item);
  }

  // ------------------------------------------------------------------ text files, videos and downloads

  async _openText(item) {
    const t = this.t;
    const header = iconButton("mdi:download-outline", t("download"), 'slot="headerActionItems" data-v="download"');
    const dlg = this._dialog({ title: item.name, width: "large", header, body: `<div id="body"><div class="center"><ha-spinner></ha-spinner></div></div>`, footer: false });
    dlg.querySelector('[data-v="download"]').addEventListener("click", () => this._download(item));
    const body = dlg.querySelector("#body");
    try {
      const { text, size, shown } = await this._readText(item);
      body.innerHTML = !size
        ? `<ha-alert alert-type="info">${esc(t("text_empty"))}</ha-alert>`
        : shown < size
        ? `<ha-alert alert-type="info">${esc(t("text_truncated", { shown: sizeText(shown), size: sizeText(size) }))}</ha-alert>`
        : "";
      if (MARKDOWN.test(item.name) && customElements.get("ha-markdown")) {
        const md = document.createElement("ha-markdown");
        md.content = text;
        md.breaks = true;
        body.append(md);
      } else {
        const pre = document.createElement("pre");
        pre.className = "text";
        pre.textContent = text;
        body.append(pre);
      }
    } catch (err) {
      body.innerHTML = `<ha-alert alert-type="warning">${esc(err.message || err)}</ha-alert>`;
    }
  }

  // A video plays from the download view (Range requests, so it seeks without loading everything).
  // <video> cannot send the auth header, so the URL is signed; removing the dialog stops playback.
  async _openVideo(item) {
    const t = this.t;
    const header = iconButton("mdi:download-outline", t("download"), 'slot="headerActionItems" data-v="download"');
    const dlg = this._dialog({ title: item.name, width: "large", header, body: `<div id="body"><div class="center"><ha-spinner></ha-spinner></div></div>`, footer: false });
    dlg.querySelector('[data-v="download"]').addEventListener("click", () => this._download(item));
    const body = dlg.querySelector("#body");
    const unplayable = () => { body.innerHTML = `<ha-alert alert-type="warning">${esc(t("video_unplayable"))}</ha-alert>`; };
    try {
      const url = `${DOWNLOAD_URL}?path=${encodeURIComponent(item.path)}`;
      const signed = await this._hass.callWS({ type: "auth/sign_path", path: url, expires: VIDEO_SIGN_S });
      const video = document.createElement("video");
      video.className = "player";
      video.controls = true;
      video.autoplay = true;
      video.playsInline = true;
      video.preload = "metadata";
      video.addEventListener("error", unplayable);
      video.src = signed.path;
      body.replaceChildren(video);
    } catch (err) {
      body.innerHTML = `<ha-alert alert-type="warning">${esc(err.message || err)}</ha-alert>`;
    }
  }

  // The start of a file through the download view, as Home Assistant's frontend reads files:
  // fetchWithAuth, with a Range request so large files cost no more than TEXT_LIMIT.
  async _readText(item) {
    const r = await this._hass.fetchWithAuth(`${DOWNLOAD_URL}?path=${encodeURIComponent(item.path)}`, {
      headers: { Range: `bytes=0-${TEXT_LIMIT - 1}` },
    });
    if (r.status === 416) return { text: "", size: 0, shown: 0 }; // an empty file has no range
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).message || r.statusText);
    const bytes = new Uint8Array(await r.arrayBuffer());
    const size = Number((r.headers.get("Content-Range") || "").split("/")[1]) || bytes.length;
    if (bytes.includes(0)) throw new Error(this.t("not_text"));
    const decoder = new TextDecoder("utf-8", { fatal: true });
    // a character cut at the end of the range is dropped, not taken for binary data
    for (let cut = 0; cut <= (size > bytes.length ? 3 : 0); cut++) {
      try {
        return { text: decoder.decode(bytes.subarray(0, bytes.length - cut)), size, shown: bytes.length };
      } catch {
        // try one byte shorter
      }
    }
    // Not UTF-8: older Windows and subtitle files use the regional code page
    const legacy = this._lang?.startsWith("sl") ? "windows-1250" : "windows-1252";
    return { text: new TextDecoder(legacy).decode(bytes), size, shown: bytes.length };
  }

  async _download(item) {
    try {
      const url = `${DOWNLOAD_URL}?path=${encodeURIComponent(item.path)}`;
      const signed = await this._hass.callWS({ type: "auth/sign_path", path: url, expires: 60 });
      const a = document.createElement("a");
      a.href = signed.path;
      a.download = item.name;
      document.body.append(a);
      a.click();
      a.remove();
    } catch (err) {
      this._error(err);
    }
  }

  _refreshThumb() {
    // the file changed (its mtime is part of the variant key): list the folder again for new thumbnails
    clearTimeout(this._refreshTimer);
    this._refreshTimer = setTimeout(() => this._reload(), 300);
  }

  // ------------------------------------------------------------------ upload

  _bindDrop() {
    const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
    const overlay = () => this.shadowRoot.getElementById("drop");
    const tileOf = (e) => e.composedPath().find((n) => n instanceof Element && n.classList?.contains("tile") && n.dataset.folder !== undefined);
    const mark = (tile) => {
      this.shadowRoot.querySelectorAll(".tile.drop").forEach((x) => x !== tile && x.classList.remove("drop"));
      tile?.classList.add("drop");
      const target = tile ? tile.dataset.folder : this._folder;
      const o = overlay();
      if (!o) return;
      if (!target) { o.classList.remove("on"); return; } // the top level: drop on a media folder
      o.querySelector("div").textContent = this.t("drop_here", { folder: this._shown(target) });
      o.classList.add("on");
    };
    const clear = () => {
      this._dragDepth = 0;
      overlay()?.classList.remove("on");
      this.shadowRoot.querySelectorAll(".tile.drop").forEach((x) => x.classList.remove("drop"));
    };
    this.addEventListener("dragenter", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      this._dragDepth++;
      mark(tileOf(e));
    });
    this.addEventListener("dragover", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      const tile = tileOf(e);
      e.dataTransfer.dropEffect = tile || this._folder ? "copy" : "none";
      mark(tile);
    });
    this.addEventListener("dragleave", (e) => {
      if (!hasFiles(e)) return;
      if (--this._dragDepth <= 0) clear();
    });
    this.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      const tile = tileOf(e);
      const folder = tile ? tile.dataset.folder : this._folder;
      clear();
      if (folder) this._upload([...e.dataTransfer.files], folder);
    });
  }

  _upload(files, folder) {
    if (!files.length) return;
    if (this._uploads.length && this._uploads.every((u) => u.state !== "busy" && u.state !== "wait")) this._uploads = [];
    for (const file of files) this._uploads.push({ file, folder, state: "wait", progress: 0, error: "" });
    this._renderUploads();
    this._pump();
  }

  _pump() {
    while (this._uploads.filter((u) => u.state === "busy").length < PARALLEL_UPLOADS) {
      const next = this._uploads.find((u) => u.state === "wait");
      if (!next) break;
      next.state = "busy";
      this._send(next).finally(() => { this._renderUploads(); this._pump(); this._afterUpload(next); });
    }
    // all done without errors: the list goes away by itself after a moment (errors stay until closed)
    clearTimeout(this._hideTimer);
    if (this._uploads.length && this._uploads.every((u) => u.state === "done")) {
      this._hideTimer = setTimeout(() => {
        if (this._uploads.every((u) => u.state === "done")) this._closeUploads();
      }, 4000);
    }
  }

  async _send(u) {
    const auth = this._hass.auth;
    try {
      if (auth?.expired && auth.refreshAccessToken) await auth.refreshAccessToken();
    } catch (err) { /* the request below reports it */ }
    const token = auth?.accessToken || auth?.data?.access_token;
    await new Promise((resolve) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${UPLOAD_URL}?folder=${encodeURIComponent(u.folder)}`);
      if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) { u.progress = e.loaded / e.total; this._renderUpload(u); }
      };
      xhr.onload = () => {
        let body = {};
        try { body = JSON.parse(xhr.responseText); } catch (err) { /* not JSON */ }
        if (xhr.status === 200) { u.state = "done"; u.progress = 1; u.path = body.path; }
        else { u.state = "error"; u.error = body.message || this.t("http_error", { status: xhr.status }); }
        resolve();
      };
      xhr.onerror = () => { u.state = "error"; u.error = this.t("network_error"); resolve(); };
      const form = new FormData();
      form.append("file", u.file, u.file.name);
      xhr.send(form);
    });
  }

  _afterUpload(u) {
    if (u.state === "done" && (u.folder === this._folder || parent(u.folder) === this._folder)) {
      clearTimeout(this._reloadTimer);
      this._reloadTimer = setTimeout(() => this._reload(), 400);
    }
  }

  _renderUploads() {
    const box = this.shadowRoot.getElementById("uploads");
    if (!box) return;
    const t = this.t;
    const total = this._uploads.length;
    if (!total) { box.hidden = true; return; }
    const done = this._uploads.filter((u) => u.state === "done").length;
    const busy = this._uploads.some((u) => u.state === "busy" || u.state === "wait");
    box.hidden = false;
    box.innerHTML = `<ha-card raised><div class="up-head"><span>${esc(t(busy ? "uploading" : "uploaded", { done, total }))}</span>
        ${busy ? "" : iconButton("mdi:close", t("close"), 'data-act="close-uploads"')}</div>
      <div class="up-list">${this._uploads.map((u, i) => `<div class="up" data-u="${i}">
        <span class="n" title="${esc(u.folder ? `${u.folder}/${u.file.name}` : u.file.name)}">${esc(u.path ? base(u.path) : u.file.name)}</span>
        <span class="s">${u.state === "done" ? `<ha-icon class="ok" icon="mdi:check-circle"></ha-icon>` : u.state === "error" ? `<ha-icon class="bad" icon="mdi:alert-circle"></ha-icon>` : `${Math.round(u.progress * 100)} %`}</span>
        ${u.state === "error" ? `<span class="err">${esc(u.error)}</span>` : `<span class="bar"><i style="width:${Math.round(u.progress * 100)}%"></i></span>`}
      </div>`).join("")}</div></ha-card>`;
  }

  _renderUpload(u) {
    const row = this.shadowRoot.querySelector(`.up[data-u="${this._uploads.indexOf(u)}"]`);
    if (!row) return;
    row.querySelector(".s").textContent = `${Math.round(u.progress * 100)} %`;
    const bar = row.querySelector(".bar i");
    if (bar) bar.style.width = `${Math.round(u.progress * 100)}%`;
  }

  _closeUploads() { this._uploads = []; this._renderUploads(); }

  // ------------------------------------------------------------------ settings

  _openSettings() {
    history.pushState(null, "", `/config/integrations/integration/${DOMAIN}`);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }
}

if (!customElements.get("shoebox-panel")) customElements.define("shoebox-panel", ShoeboxPanel);
