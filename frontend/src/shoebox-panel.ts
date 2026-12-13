// The sidebar panel "Shoebox" of the shoebox component: files and folders in the chosen
// media folders, as far as the user's grants go (what they may not change has no button; the
// server checks every request) (thumbnails, upload by drop or picker, rename, move, delete, rotate, crop, text
// preview, video player, download). Lit + TypeScript on the kit's KitPanel (hass, narrow, route,
// firstHass(), callWS()); its toolbar carries the panel's actions. Home Assistant's elements from
// the kit (ha-button, ha-dropdown) and Web Awesome's (wa-input, wa-dialog, wa-callout,
// wa-spinner), with Home Assistant's theme variables.
//
//   /shoebox                       the top level: the media folders (with one, that folder)
//   /shoebox/folder/local/Family   a folder
//
// The dialogs are elements of their own (shoebox/dialog.ts, viewer.ts, file-dialog.ts,
// display.ts), added to the page when opened and removed when closed.

import {
  mdiAccountMultipleOutline,
  mdiAlertCircle,
  mdiAlphaABoxOutline,
  mdiCheckCircle,
  mdiChevronRight,
  mdiClose,
  mdiCogOutline,
  mdiDeleteOutline,
  mdiDotsVertical,
  mdiDownloadOutline,
  mdiFileMusicOutline,
  mdiFileOutline,
  mdiFileVideoOutline,
  mdiFolder,
  mdiFolderHomeOutline,
  mdiFolderMoveOutline,
  mdiFolderOpenOutline,
  mdiFolderPlusOutline,
  mdiFormatListBulletedSquare,
  mdiGrid,
  mdiImageBrokenVariant,
  mdiImageOutline,
  mdiImagePlusOutline,
  mdiMagnify,
  mdiMonitorEye,
  mdiPlayCircleOutline,
  mdiRefresh,
  mdiRenameOutline,
  mdiTextBoxOutline,
  mdiUpload,
} from "@mdi/js";
import { css, html, nothing, type PropertyValues, type TemplateResult } from "lit";

import { cardStyles, KitPanel } from "./kit/index.js";
import { alertBox, commonStyles, type Field, type Hass, type Host, iconButton, menuItem, messageOf, selected, spinner } from "./shoebox/common.js";
import { ShoeboxConfirm, type ShoeboxDialog, ShoeboxMove, ShoeboxPrompt } from "./shoebox/dialog.js";
import { ShoeboxDisplay } from "./shoebox/display.js";
import { ShoeboxFile } from "./shoebox/file-dialog.js";
import { ShoeboxSharing } from "./shoebox/sharing.js";
import {
  AUDIO, base, DOWNLOAD_URL, folderOfRoute, type Item, type Listing, parent, playable, previewable, routeOf, shownPath,
  shownView, sizeText, storedView, storeView, UPLOAD_URL, type View, VIEWS,
} from "./shoebox/files.js";
import { type Key, type T, textsFor } from "./shoebox/i18n.js";
import { ShoeboxViewer } from "./shoebox/viewer.js";

const DOMAIN = "shoebox";
const PARALLEL_UPLOADS = 3;
const STALE_MS = 25 * 60_000;
const VIEW_ICONS: Record<View, string> = { auto: mdiAlphaABoxOutline, grid: mdiGrid, list: mdiFormatListBulletedSquare };

interface Upload {
  file: File;
  folder: string;
  state: "wait" | "busy" | "done" | "error";
  progress: number;
  error: string;
  path?: string;
}

export class ShoeboxPanel extends KitPanel implements Host {
  static properties = {
    narrow: { type: Boolean, reflect: true },
    _folder: { state: true },
    _items: { state: true },
    _titles: { state: true },
    _loading: { state: true },
    _loadError: { state: true },
    _view: { state: true },
    _searchOpen: { state: true },
    _query: { state: true },
    _more: { state: true },
    _uploads: { state: true },
    _drop: { state: true },
    _broken: { state: true },
    _write: { state: true },
    _sharing: { state: true },
  };

  static styles = [
    KitPanel.styles,
    cardStyles,
    commonStyles,
    css`
      :host { display: flex; flex-direction: column; height: 100%; -webkit-font-smoothing: var(--ha-font-smoothing, antialiased); }
      .toolbar { flex: none; padding: 0 12px; border-bottom: 1px solid var(--divider-color); }
      .toolbar .title { margin-left: 24px; font-size: var(--ha-font-size-xl, 20px); }
      :host([narrow]) .toolbar .title { margin-left: 8px; }
      .scroller { flex: 1; overflow: auto; position: relative; }
      main { padding: 0; }
      .content { padding: var(--ha-space-4, 16px); max-width: 1600px; margin: 0 auto; box-sizing: border-box; }
      :host([narrow]) .content { padding: var(--ha-space-2, 8px); }
      .crumbs { display: flex; flex-wrap: wrap; align-items: center; gap: 2px; margin: 0 0 var(--ha-space-4, 16px);
        font-size: var(--ha-font-size-l, 16px); color: var(--secondary-text-color); }
      .crumbs a { display: inline-flex; align-items: center; gap: 4px; color: var(--primary-color); text-decoration: none; cursor: pointer; padding: 4px 6px; border-radius: var(--ha-border-radius-sm, 4px); }
      .crumbs a:hover { background: var(--secondary-background-color); }
      .crumbs .here { color: var(--primary-text-color); padding: 4px 6px; font-weight: var(--ha-font-weight-medium, 500); }
      .crumbs .here.home { display: inline-flex; align-items: center; gap: 4px; }
      .crumbs wa-icon { font-size: 18px; width: 1em; min-width: 0; display: flex; } /* no line box around the glyph: centred on the text */
      .count { margin-inline-start: auto; font-size: var(--ha-font-size-s, 12px); }
      .card { padding: 0; margin: 0; box-shadow: none; }
      .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(var(--mm-tile, 160px), 1fr)); gap: var(--ha-space-4, 16px); }
      :host([narrow]) .grid { --mm-tile: 140px; gap: var(--ha-space-2, 8px); }
      .tile { cursor: pointer; content-visibility: auto; contain-intrinsic-size: auto 220px; }
      .tile .card { overflow: hidden; height: 100%; box-sizing: border-box; transition: box-shadow 0.1s; }
      .tile.drop .card { outline: 2px solid var(--primary-color); outline-offset: 2px; }
      .thumb { position: relative; padding-bottom: 100%; background: var(--secondary-background-color); }
      .thumb img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }
      .thumb wa-icon { position: absolute; inset: 0; margin: auto; width: 40%; height: 40%; min-width: 0; font-size: 64px;
        color: var(--secondary-text-color); }
      .thumb wa-icon.folder { color: var(--primary-color); }
      /* a play badge over a video poster (grid and list) */
      .thumb wa-icon.play, .row .pic wa-icon.play { color: #fff; filter: drop-shadow(0 1px 2px rgba(0, 0, 0, 0.7)); pointer-events: none; }
      .row .pic { position: relative; }
      .row .pic wa-icon.play { position: absolute; inset: 0; margin: auto; width: 60%; height: 60%; font-size: 24px; }
      .tile:hover .thumb img { filter: brightness(85%); }
      .label { display: flex; align-items: center; min-height: 48px; padding-inline-start: var(--ha-space-3, 12px); }
      .label .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--ha-font-size-m, 14px); }
      .list { display: flex; flex-direction: column; }
      .list .tile { contain-intrinsic-size: auto 56px; border-radius: var(--ha-border-radius-md, 8px); }
      .list .tile:hover { background: var(--secondary-background-color); }
      .list .tile.drop { outline: 2px solid var(--primary-color); }
      .row { display: grid; grid-template-columns: 40px 1fr auto; align-items: center; gap: var(--ha-space-3, 12px);
        min-height: 56px; padding-inline-start: var(--ha-space-2, 8px); }
      .row .pic { width: 40px; height: 40px; border-radius: var(--ha-border-radius-sm, 4px); overflow: hidden;
        display: flex; align-items: center; justify-content: center; color: var(--secondary-text-color); font-size: 24px; }
      .row .pic img { width: 100%; height: 100%; object-fit: cover; }
      .row .pic wa-icon.folder { color: var(--primary-color); }
      .row .text { min-width: 0; }
      .row .name, .row .sub { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .row .sub { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); }
      .label .sub { display: block; color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px);
        overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .label .text { flex: 1; min-width: 0; }
      .label .text .name { display: block; }
      #searchbar { display: flex; gap: var(--ha-space-2, 8px); align-items: center; padding: var(--ha-space-2, 8px) var(--ha-space-4, 16px);
        border-bottom: 1px solid var(--divider-color); background: var(--primary-background-color); position: sticky; top: 0; z-index: 2; }
      #searchbar wa-input { flex: 1; }
      .empty { padding: var(--ha-space-8, 32px) var(--ha-space-4, 16px); text-align: center; color: var(--secondary-text-color); }
      .empty wa-icon { font-size: 24px; }
      #drop { position: fixed; inset: 0; z-index: 5; display: none; align-items: flex-end; justify-content: center; pointer-events: none;
        background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.08); box-shadow: inset 0 0 0 3px var(--primary-color); }
      #drop.on { display: flex; }
      #drop div { margin-bottom: calc(var(--ha-space-6, 24px) + var(--safe-area-inset-bottom, 0px)); padding: 12px 20px; border-radius: var(--ha-border-radius-pill, 999px);
        background: var(--primary-color); color: var(--text-primary-color); font-weight: var(--ha-font-weight-medium, 500); box-shadow: var(--ha-box-shadow-m, 0 2px 6px rgba(0,0,0,.3)); }
      #uploads { position: fixed; z-index: 4; right: var(--ha-space-4, 16px); bottom: calc(var(--ha-space-4, 16px) + var(--safe-area-inset-bottom, 0px)); width: 360px; max-width: calc(100vw - 32px); }
      :host([narrow]) #uploads { right: 8px; left: 8px; width: auto; max-width: none; }
      #uploads .card { max-height: 50vh; display: flex; flex-direction: column; box-shadow: var(--ha-box-shadow-l, 0 4px 12px rgba(0, 0, 0, 0.2)); }
      .up-head { display: flex; align-items: center; min-height: 48px; padding: 4px 4px 4px 16px; font-weight: var(--ha-font-weight-medium, 500); border-bottom: 1px solid var(--divider-color); }
      .up-head span { flex: 1; }
      .up-list { overflow: auto; padding: 4px 0; }
      .up { display: grid; grid-template-columns: 1fr auto; gap: 2px 8px; padding: 6px 16px; font-size: var(--ha-font-size-s, 12px); align-items: center; }
      .up .n { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .up wa-icon { font-size: 18px; }
      .up .ok { color: var(--success-color, #43a047); } .up .bad { color: var(--error-color, #db4437); }
      .bar { grid-column: 1 / -1; height: 4px; border-radius: 2px; background: var(--divider-color); overflow: hidden; }
      .bar i { display: block; height: 100%; width: 0; background: var(--primary-color); transition: width 0.2s; }
      .up .err { grid-column: 1 / -1; color: var(--error-color, #db4437); }
      .tile:focus-visible, .crumbs a:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
    `,
  ];

  declare narrow: boolean;
  declare _folder: string;
  declare _items: Item[];
  declare _titles: Record<string, string>;
  declare _loading: boolean;
  declare _loadError: string;
  declare _view: View;
  declare _searchOpen: boolean;
  declare _query: string; // a search shown instead of the folder
  declare _more: boolean; // the search found more than it shows
  declare _uploads: Upload[];
  /** A drag with files over the panel: the folder it would upload into (null: no drag). */
  declare _drop: { folder: string; tile: string | null } | null;
  /** Thumbnails that could not be shown (file gone, unreadable): an icon instead. */
  declare _broken: Set<string>;
  /** The user may upload and make folders in the folder shown. */
  declare _write: boolean;
  /** The grants the user may change here, narrowest first (the sharing dialog). */
  declare _sharing: string[];

  private _single: string | null = null; // the one chosen media folder, if there is one
  private _shownFolder: string | null = null;
  private _loadedOnce = false;
  private _loadedAt = 0;
  private _seq = 0;
  private _ready = false;
  private _dragDepth = 0;
  private _staleTimer?: ReturnType<typeof setInterval>;
  private _hideTimer?: ReturnType<typeof setTimeout>;
  private _reloadTimer?: ReturnType<typeof setTimeout>;
  private _refreshTimer?: ReturnType<typeof setTimeout>;
  private _texts?: { lang: string; t: T };

  constructor() {
    super();
    this._folder = "";
    this._items = [];
    this._titles = {};
    this._loading = false;
    this._loadError = "";
    this._view = storedView();
    this._searchOpen = false;
    this._query = "";
    this._more = false;
    this._uploads = [];
    this._drop = null;
    this._broken = new Set();
    this._write = false;
    this._sharing = [];
    this._bindDrop();
  }

  declare hass?: Hass;

  // ------------------------------------------------------------------ Host (for the dialogs)

  get lang(): string {
    return this.language;
  }

  get t(): T {
    const lang = this.language;
    if (this._texts?.lang !== lang) this._texts = { lang, t: textsFor(this.hass) };
    return this._texts.t;
  }

  get items(): Item[] {
    return this._items;
  }

  ws<R>(type: string, data: Record<string, unknown> = {}): Promise<R> {
    return this.callWS<R>({ type: `${DOMAIN}/${type}`, ...data });
  }

  async action<R>(service: string, data: Record<string, unknown>): Promise<R | undefined> {
    const r = await this.callWS<{ response?: R }>({ type: "call_service", domain: DOMAIN, service, service_data: data, return_response: true });
    return r?.response;
  }

  /** A path as Home Assistant's media browser names it: the media folder by its directory's name. */
  shown(path: string): string {
    return shownPath(path, this._single, this._titles, this.t("media"));
  }

  toast(message: string): void {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  fail(err: unknown): void {
    this.toast(this.t("error", { message: messageOf(err) }));
  }

  reload(): Promise<void> {
    return this._query ? this._runSearch() : this._loadFolder();
  }

  refreshThumb(): void {
    // the file changed (its mtime is part of the variant key): list the folder again for new thumbnails
    clearTimeout(this._refreshTimer);
    this._refreshTimer = setTimeout(() => void this.reload(), 300);
  }

  // ------------------------------------------------------------------ lifecycle, routing

  // Thumbnail URLs are signed for an hour and reused for half of that: list the folder again
  // before the ones not loaded yet (they load lazily, on scrolling) expire.
  connectedCallback(): void {
    super.connectedCallback();
    clearInterval(this._staleTimer);
    this._staleTimer = setInterval(() => {
      if (this._loadedAt && Date.now() - this._loadedAt > STALE_MS && !document.hidden) void this.reload();
    }, 60_000);
  }

  disconnectedCallback(): void {
    super.disconnectedCallback();
    clearInterval(this._staleTimer);
  }

  // Home Assistant sets hass on every state change: draw again only when the language or the
  // theme changed (or something of the panel's own).
  protected shouldUpdate(changed: PropertyValues<this>): boolean {
    if (changed.size === 1 && changed.has("hass")) {
      const old = changed.get("hass") as Hass | undefined;
      if (old && this.hass) {
        const lang = (h: Hass) => h.locale?.language || h.language;
        return lang(old) !== lang(this.hass) || Boolean(old.themes?.darkMode) !== Boolean(this.hass.themes?.darkMode);
      }
    }
    return true;
  }

  protected firstHass(): void {
    this._ready = true;
    this._applyRoute();
  }

  protected willUpdate(changed: PropertyValues<this>): void {
    super.willUpdate(changed);
    if (changed.has("route") && this._ready && changed.get("route") !== undefined) this._applyRoute();
  }

  private _applyRoute(): void {
    let folder = folderOfRoute(this.route?.path);
    // With one chosen media folder, the top level is that folder, as in Home Assistant's media browser
    if (!folder && this._single) folder = this._single;
    if (folder === this._folder && this._loadedOnce) return;
    if (folder !== this._folder) this._clearSearch();
    this._folder = folder;
    this._loadedOnce = true;
    void this._loadFolder();
  }

  // The chosen media folders come with every listing: remember whether there is only one
  private _learnFolders(titles: Record<string, string> | undefined): void {
    const ids = Object.keys(titles ?? {});
    this._single = ids.length === 1 ? ids[0] : null;
  }

  private _navigate(folder = ""): void {
    history.pushState(null, "", routeOf(this.route?.prefix || "/shoebox", folder, this._single));
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  // ------------------------------------------------------------------ listing and search

  private async _loadFolder(): Promise<void> {
    if (!this._items.length || this._shownFolder !== this._folder) this._loading = true;
    this._loadError = "";
    const seq = ++this._seq;
    try {
      const r = await this.ws<Listing>("browse", { path: this._folder });
      if (seq !== this._seq) return; // a newer listing was asked for meanwhile
      this._learnFolders(r.titles);
      if (!this._folder && this._single) {
        // only now known: open that folder instead
        this._folder = this._single;
        return this._loadFolder();
      }
      this._loadedAt = Date.now();
      this._items = r.items;
      this._titles = r.titles;
      this._write = r.write === true;
      this._sharing = r.sharing ?? [];
      this._shownFolder = r.path ?? this._folder;
      this._loading = false;
    } catch (err) {
      if (seq !== this._seq) return;
      this._loading = false;
      this._loadError = messageOf(err);
    }
  }

  private async _runSearch(): Promise<void> {
    this._loading = true;
    this._loadError = "";
    const seq = ++this._seq;
    try {
      const r = await this.ws<Listing>("search", { path: this._folder, query: this._query });
      if (seq !== this._seq) return;
      this._loadedAt = Date.now();
      this._items = r.items;
      this._titles = r.titles;
      this._learnFolders(r.titles);
      this._more = Boolean(r.more);
      this._shownFolder = null; // the folder itself is not shown
      this._loading = false;
    } catch (err) {
      if (seq !== this._seq) return;
      this._loading = false;
      this._loadError = messageOf(err);
    }
  }

  private _setView(view: View): void {
    this._view = view;
    storeView(view);
  }

  // Search, like Home Assistant's media browser: names in this folder and every folder below it
  private _toggleSearch(): void {
    this._searchOpen = !this._searchOpen;
    if (this._searchOpen) {
      requestAnimationFrame(() => this.renderRoot.querySelector<HTMLElement>("#search-input")?.focus());
    } else if (this._query) {
      this._clearSearch();
      void this._loadFolder();
    }
  }

  private _clearSearch(): void {
    this._query = "";
    this._more = false;
    const input = this.renderRoot.querySelector<Field>("#search-input");
    if (input) input.value = "";
  }

  private _submitSearch(): void {
    const query = (this.renderRoot.querySelector<Field>("#search-input")?.value ?? "").trim();
    if (!query) {
      this._clearSearch();
      void this._loadFolder();
      return;
    }
    this._query = query;
    void this._runSearch();
  }

  // ------------------------------------------------------------------ opening and the menus

  private _open(item: Item, fromMenu = false): void {
    if (item.type === "folder") this._navigate(item.path);
    else if (item.type === "image") this.openDialog(ShoeboxViewer.create(item));
    else if (item.type === "video") this.openDialog(ShoeboxFile.create(item, "video"));
    else if (fromMenu || previewable(item)) this.openDialog(ShoeboxFile.create(item, "text"));
  }

  private _tileClick(ev: MouseEvent, item: Item): void {
    // the tile's menu handles its own clicks
    if (ev.composedPath().some((n) => n instanceof Element && n.classList.contains("item-menu"))) return;
    this._open(item);
  }

  private _itemMenu(ev: Event, item: Item): void {
    const v = selected(ev);
    if (v === "open") this._open(item, true);
    else if (v === "download") void this.download(item);
    else if (v === "display") this.openDisplay(item);
    else if (v === "rename") this.rename(item);
    else if (v === "move") void this.move(item);
    else if (v === "delete") this.confirmDelete(item);
  }

  private _settingsMenu(ev: Event): void {
    const v = selected(ev);
    if (v === "settings") this._openSettings();
    else if (v === "search") this._toggleSearch();
    else if (v.startsWith("view-")) this._setView(v.slice(5) as View);
  }

  private _openSharing(): void {
    this.openDialog(ShoeboxSharing.create(this._folder, this));
  }

  private _openSettings(): void {
    history.pushState(null, "", `/config/integrations/integration/${DOMAIN}`);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }

  /** Adds a dialog to the page; it opens itself, and removes itself when closed. */
  openDialog(dialog: ShoeboxDialog): void {
    dialog.host = this;
    (this.renderRoot.querySelector("#dialogs") ?? this.renderRoot).appendChild(dialog);
  }

  // ------------------------------------------------------------------ file actions

  private _newFolder(): void {
    const t = this.t;
    this.openDialog(
      ShoeboxPrompt.create({
        heading: t("new_folder"),
        label: t("folder_name"),
        value: "",
        primary: t("create"),
        onValue: async (name) => {
          const path = this._folder ? `${this._folder}/${name}` : name;
          await this.action("create_folder", { path });
          await this.reload();
        },
      }),
    );
  }

  rename(item: Item, after?: (path?: string) => void): void {
    const t = this.t;
    this.openDialog(
      ShoeboxPrompt.create({
        heading: t("rename"),
        label: t("new_name"),
        value: item.name,
        primary: t("rename"),
        selectStem: item.type !== "folder",
        onValue: async (name) => {
          if (name === item.name) return;
          const r = await this.action<{ path?: string }>("rename", { path: item.path, name });
          await this.reload();
          after?.(r?.path);
        },
      }),
    );
  }

  async move(item: Item, after?: (to: string) => void): Promise<void> {
    let folders: string[];
    try {
      folders = (await this.ws<{ folders: string[] }>("folders")).folders;
    } catch (err) {
      this.fail(err);
      return;
    }
    this.openDialog(ShoeboxMove.create(item, folders, this, after));
  }

  confirmDelete(item: Item, after?: () => void): void {
    const t = this.t;
    this.openDialog(
      ShoeboxConfirm.create({
        heading: t("delete_title", { name: item.name }),
        text: item.type === "folder" ? t("delete_folder") : t("delete_file"),
        primary: t("delete"),
        onConfirm: async () => {
          await this.action("delete", { path: item.path });
          await this.reload();
          after?.();
        },
      }),
    );
  }

  openDisplay(item: Item): void {
    this.openDialog(ShoeboxDisplay.create(item, this.t("display_title", { name: item.name })));
  }

  async download(item: Item): Promise<void> {
    try {
      const url = `${DOWNLOAD_URL}?path=${encodeURIComponent(item.path)}`;
      const signed = await this.callWS<{ path: string }>({ type: "auth/sign_path", path: url, expires: 60 });
      const a = document.createElement("a");
      a.href = signed.path;
      a.download = item.name;
      document.body.append(a);
      a.click();
      a.remove();
    } catch (err) {
      this.fail(err);
    }
  }

  // ------------------------------------------------------------------ upload

  private _bindDrop(): void {
    const hasFiles = (e: DragEvent) => [...(e.dataTransfer?.types ?? [])].includes("Files");
    const tileOf = (e: DragEvent): string | null => {
      const tile = e.composedPath().find((n) => n instanceof HTMLElement && n.classList.contains("tile") && n.dataset.folder !== undefined);
      return tile ? ((tile as HTMLElement).dataset.folder ?? null) : null;
    };
    const mark = (tile: string | null) => {
      const folder = tile ?? (this._write ? this._folder : "");
      // the top level: drop on a media folder
      this._drop = { folder, tile };
    };
    const clear = () => {
      this._dragDepth = 0;
      this._drop = null;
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
      // the folder shown takes files when the user may change it; a folder's tile: the server decides
      if (e.dataTransfer) e.dataTransfer.dropEffect = tile || (this._folder && this._write) ? "copy" : "none";
      if (tile !== this._drop?.tile) mark(tile);
    });
    this.addEventListener("dragleave", (e) => {
      if (!hasFiles(e)) return;
      if (--this._dragDepth <= 0) clear();
    });
    this.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      const tile = tileOf(e);
      const folder = tile ?? (this._write ? this._folder : "");
      clear();
      if (folder) this._upload([...(e.dataTransfer?.files ?? [])], folder);
    });
  }

  private _picked(ev: Event): void {
    const input = ev.target as HTMLInputElement;
    this._upload([...(input.files ?? [])], this._folder);
    input.value = "";
  }

  private _upload(files: File[], folder: string): void {
    if (!files.length) return;
    let list = this._uploads;
    if (list.length && list.every((u) => u.state !== "busy" && u.state !== "wait")) list = [];
    this._uploads = [...list, ...files.map((file): Upload => ({ file, folder, state: "wait", progress: 0, error: "" }))];
    this._pump();
  }

  private _pump(): void {
    while (this._uploads.filter((u) => u.state === "busy").length < PARALLEL_UPLOADS) {
      const next = this._uploads.find((u) => u.state === "wait");
      if (!next) break;
      next.state = "busy";
      void this._send(next).finally(() => {
        this.requestUpdate();
        this._pump();
        this._afterUpload(next);
      });
    }
    // all done without errors: the list goes away by itself after a moment (errors stay until closed)
    clearTimeout(this._hideTimer);
    if (this._uploads.length && this._uploads.every((u) => u.state === "done")) {
      this._hideTimer = setTimeout(() => {
        if (this._uploads.every((u) => u.state === "done")) this._closeUploads();
      }, 4000);
    }
  }

  private async _send(u: Upload): Promise<void> {
    const auth = this.hass?.auth;
    try {
      if (auth?.expired && auth.refreshAccessToken) await auth.refreshAccessToken();
    } catch {
      /* the request below reports it */
    }
    const token = auth?.accessToken || auth?.data?.access_token;
    await new Promise<void>((resolve) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${UPLOAD_URL}?folder=${encodeURIComponent(u.folder)}`);
      if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          u.progress = e.loaded / e.total;
          this.requestUpdate();
        }
      };
      xhr.onload = () => {
        let body: { path?: string; message?: string } = {};
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          /* not JSON */
        }
        if (xhr.status === 200) {
          u.state = "done";
          u.progress = 1;
          u.path = body.path;
        } else {
          u.state = "error";
          u.error = body.message || this.t("http_error", { status: xhr.status });
        }
        resolve();
      };
      xhr.onerror = () => {
        u.state = "error";
        u.error = this.t("network_error");
        resolve();
      };
      const form = new FormData();
      form.append("file", u.file, u.file.name);
      xhr.send(form);
    });
  }

  private _afterUpload(u: Upload): void {
    if (u.state === "done" && (u.folder === this._folder || parent(u.folder) === this._folder)) {
      clearTimeout(this._reloadTimer);
      this._reloadTimer = setTimeout(() => void this.reload(), 400);
    }
  }

  private _closeUploads(): void {
    this._uploads = [];
  }

  // ------------------------------------------------------------------ drawing

  protected heading(): string {
    return this.t("title");
  }

  private _key(ev: KeyboardEvent): void {
    // Tiles and breadcrumbs are not buttons: Enter and Space work them like a click
    if ((ev.key === "Enter" || ev.key === " ") && ev.target === ev.currentTarget) {
      ev.preventDefault();
      (ev.currentTarget as HTMLElement).click();
    }
  }

  private _thumb(it: Item): TemplateResult {
    if (it.type === "folder") return html`<wa-icon class="folder" .path=${mdiFolder}></wa-icon>`;
    // a video shows its poster still (a server-rendered JPEG), with a play badge over it
    if ((it.type === "image" || it.type === "video") && it.thumb && !this._broken.has(it.thumb)) {
      const src = it.thumb;
      const img = html`<img loading="lazy" decoding="async" alt="" src=${src}
        @error=${() => (this._broken = new Set(this._broken).add(src))} />`;
      return it.type === "video"
        ? html`${img}<wa-icon class="play" .path=${mdiPlayCircleOutline}></wa-icon>`
        : img;
    }
    if (it.type === "image") return html`<wa-icon .path=${mdiImageBrokenVariant}></wa-icon>`;
    if (it.type === "video") return html`<wa-icon .path=${mdiFileVideoOutline}></wa-icon>`;
    return html`<wa-icon .path=${AUDIO.test(it.name) ? mdiFileMusicOutline : mdiFileOutline}></wa-icon>`;
  }

  private _menuFor(it: Item): TemplateResult {
    const t = this.t;
    const open = it.type !== "file" || previewable(it) || playable(it);
    const openIcon = it.type === "folder" ? mdiFolderOpenOutline : it.type === "image" ? mdiImageOutline : playable(it) ? mdiPlayCircleOutline : mdiTextBoxOutline;
    return html`<ha-dropdown class="item-menu" placement="bottom-end" @wa-select=${(ev: Event) => this._itemMenu(ev, it)}>
      ${iconButton({ path: mdiDotsVertical, label: t("menu"), slot: "trigger" })}
      ${open ? menuItem("open", openIcon, t("open")) : nothing}
      ${it.type === "image" ? menuItem("display", mdiMonitorEye, t("display_try")) : nothing}
      ${it.type !== "folder" ? menuItem("download", mdiDownloadOutline, t("download")) : nothing}
      ${it.write
        ? html`${menuItem("rename", mdiRenameOutline, t("rename"))} ${menuItem("move", mdiFolderMoveOutline, t("move"))}
            ${menuItem("delete", mdiDeleteOutline, t("delete"), true)}`
        : nothing}
    </ha-dropdown>`;
  }

  private _crumbs(): TemplateResult {
    const t = this.t;
    const parts = this._folder ? this._folder.split("/") : [];
    // with one media folder, it is the top: "Media" stands for it, and it gets no step of its own
    const skip = this._single && parts[0] === this._single ? 1 : 0;
    const home = html`<wa-icon .path=${mdiFolderHomeOutline}></wa-icon>${t("media")}`;
    const crumb = (path: string, text: unknown) =>
      html`<a data-path=${path} tabindex="0" role="link" @click=${() => this._navigate(path)} @keydown=${this._key}>${text}</a>`;
    const steps: unknown[] = [parts.length > skip ? crumb("", home) : html`<span class="here home">${home}</span>`];
    parts.forEach((p, i) => {
      if (i < skip) return;
      const path = parts.slice(0, i + 1).join("/");
      const name = i === 0 ? this.shown(p) : p;
      steps.push(html`<wa-icon .path=${mdiChevronRight}></wa-icon>`);
      steps.push(i === parts.length - 1 ? html`<span class="here">${name}</span>` : crumb(path, name));
    });
    const searching = !!this._query;
    const count = searching ? t(this._more ? "results_more" : "results", { count: this._items.length }) : t("items", { count: this._items.length });
    return html`<div class="crumbs">${steps}<span class="count">${count}</span></div>`;
  }

  private _searchLabel(): string {
    const parts = this._folder ? this._folder.split("/") : [];
    const skip = this._single && parts[0] === this._single ? 1 : 0;
    // as Home Assistant's media browser: "Search <the folder>"
    const here = parts.length > skip ? (parts.length === 1 ? this.shown(parts[0]) : parts[parts.length - 1]) : this.t("media");
    return this.t("search_in", { folder: here });
  }

  private _tiles(): TemplateResult {
    const t = this.t;
    const searching = !!this._query;
    // the media folders themselves cannot be renamed, moved or deleted
    const top = !this._folder && !searching;
    const view = shownView(this._view, this._items);
    const lang = this.language;
    const sub = (it: Item) =>
      searching
        ? this.shown(parent(it.path)) // where the result is
        : [it.type !== "folder" ? sizeText(it.size ?? 0) : "", it.modified ? new Date(it.modified * 1000).toLocaleDateString(lang) : ""]
            .filter(Boolean)
            .join(" · ");
    if (!this._items.length) {
      const empty = searching
        ? t("no_results", { query: this._query })
        : !this._folder
          ? t("nothing_shared") // the top level lists every media folder the user may open
          : t(this._write ? "empty" : "empty_read");
      return html`<div class="card"><div class="empty"><wa-icon .path=${searching ? mdiMagnify : mdiImagePlusOutline}></wa-icon><p>${empty}</p></div></div>`;
    }
    const drop = this._drop?.tile;
    return html`<div class=${view}>
      ${this._items.map((it) => {
        const name = html`<span class="text"><span class="name">${it.name}</span>${view === "list" || searching ? html`<span class="sub">${sub(it)}</span>` : nothing}</span>`;
        const menu = top ? nothing : this._menuFor(it);
        const inner =
          view === "list"
            ? html`<div class="row"><div class="pic">${this._thumb(it)}</div>${name}${menu}</div>`
            : html`<div class="card"><div class="thumb">${this._thumb(it)}</div><div class="label">${name}${menu}</div></div>`;
        return html`<div class="tile ${it.type === "folder" && drop === it.path ? "drop" : ""}" tabindex="0" role="button" aria-label=${it.name}
          data-folder=${it.type === "folder" ? it.path : nothing} title="${it.name}${it.type !== "folder" ? ` · ${sizeText(it.size ?? 0)}` : ""}"
          @click=${(ev: MouseEvent) => this._tileClick(ev, it)} @keydown=${this._key}>${inner}</div>`;
      })}
    </div>`;
  }

  private _renderContent(): unknown {
    if (this._loading) return spinner();
    if (this._loadError) {
      // a failed listing: what went wrong, and the way back to the top
      return html`${alertBox("danger", this._loadError)}
        ${this._query
          ? nothing
          : html`<div class="crumbs"><a tabindex="0" role="link" @click=${() => this._navigate("")} @keydown=${this._key}
              ><wa-icon .path=${mdiFolderHomeOutline}></wa-icon>${this.t("media")}</a
            ></div>`}`;
    }
    return html`${this._crumbs()}${this._tiles()}`;
  }

  private _renderUploads(): unknown {
    const t = this.t;
    const total = this._uploads.length;
    if (!total) return nothing;
    const done = this._uploads.filter((u) => u.state === "done").length;
    const busy = this._uploads.some((u) => u.state === "busy" || u.state === "wait");
    const pct = (u: Upload) => Math.round(u.progress * 100);
    return html`<div id="uploads">
      <div class="card">
        <div class="up-head"><span>${t(busy ? "uploading" : "uploaded", { done, total })}</span>
          ${busy ? nothing : iconButton({ path: mdiClose, label: t("close"), v: "close-uploads", onClick: () => this._closeUploads() })}</div>
        <div class="up-list">
          ${this._uploads.map(
            (u) => html`<div class="up">
              <span class="n" title=${u.folder ? `${u.folder}/${u.file.name}` : u.file.name}>${u.path ? base(u.path) : u.file.name}</span>
              <span class="s">${u.state === "done"
                ? html`<wa-icon class="ok" .path=${mdiCheckCircle}></wa-icon>`
                : u.state === "error"
                  ? html`<wa-icon class="bad" .path=${mdiAlertCircle}></wa-icon>`
                  : `${pct(u)} %`}</span>
              ${u.state === "error" ? html`<span class="err">${u.error}</span>` : html`<span class="bar"><i style="width:${pct(u)}%"></i></span>`}
            </div>`,
          )}
        </div>
      </div>
    </div>`;
  }

  protected renderContent(): unknown {
    return nothing; // render() below draws the whole panel
  }

  render() {
    const t = this.t;
    const top = !this._folder; // the top level lists the media folders: uploads and new folders go into one of them
    const filesOnly = top || (!!this._loadError && !this._query) || !this._write;
    const dropText = this._drop?.folder ? t("drop_here", { folder: this.shown(this._drop.folder) }) : "";
    return html`
      <div class="toolbar">
        <ha-menu-button .hass=${this.hass} .narrow=${this.narrow}></ha-menu-button>
        <div class="title">${this.heading()}</div>
        ${filesOnly ? nothing : iconButton({ path: mdiFolderPlusOutline, label: t("new_folder"), v: "new-folder", onClick: () => this._newFolder() })}
        ${filesOnly
          ? nothing
          : iconButton({ path: mdiUpload, label: t("upload"), v: "upload", onClick: () => this.renderRoot.querySelector<HTMLInputElement>("#picker")?.click() })}
        ${this._sharing.length && !this._loadError
          ? iconButton({ path: mdiAccountMultipleOutline, label: t("sharing"), v: "sharing", onClick: () => this._openSharing() })
          : nothing}
        ${iconButton({ path: mdiRefresh, label: t("refresh"), v: "refresh", onClick: () => void this.reload() })}
        <ha-dropdown placement="bottom-end" id="settings-menu" @wa-select=${this._settingsMenu}>
          ${iconButton({ path: mdiDotsVertical, label: t("menu"), slot: "trigger" })}
          <ha-dropdown-item value="search" class=${this._searchOpen ? "on" : ""}><wa-icon slot="icon" .path=${mdiMagnify}></wa-icon>${t("search")}</ha-dropdown-item>
          <wa-divider></wa-divider>
          ${VIEWS.map(
            (v) => html`<ha-dropdown-item value="view-${v}" class=${v === this._view ? "on" : ""}
              ><wa-icon slot="icon" .path=${VIEW_ICONS[v]}></wa-icon>${t(`view_${v}` as Key)}</ha-dropdown-item
            >`,
          )}
          ${this.hass?.user?.is_admin
            ? html`<wa-divider></wa-divider>${menuItem("settings", mdiCogOutline, t("rotations_and_settings"))}`
            : nothing}
        </ha-dropdown>
      </div>
      <div class="scroller">
        <div id="searchbar" ?hidden=${!this._searchOpen}>
          <wa-input id="search-input" type="search" with-clear label=${this._searchLabel()}
            @keydown=${(ev: KeyboardEvent) => {
              if (ev.key === "Enter") {
                ev.preventDefault();
                this._submitSearch();
              }
            }}
            @input=${(ev: Event) => {
              // the clear button (×) empties the field: show the folder again
              if (!(ev.target as Field).value && this._query) this._submitSearch();
            }}></wa-input>
          <ha-button id="search-go" appearance="filled" @click=${() => this._submitSearch()}>${t("search")}</ha-button>
        </div>
        <main>
          ${this.error ? html`<p class="error" role="alert">${this.error}</p>` : nothing}
          <div class="content" id="content">${this._renderContent()}</div>
        </main>
      </div>
      <input type="file" id="picker" multiple accept="image/*,video/*,audio/*" hidden @change=${this._picked} />
      <div id="drop" class=${dropText ? "on" : ""}><div>${dropText}</div></div>
      ${this._renderUploads()}
      <div id="dialogs"></div>
    `;
  }
}

if (!customElements.get("shoebox-panel")) customElements.define("shoebox-panel", ShoeboxPanel);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-panel": ShoeboxPanel;
  }
}
