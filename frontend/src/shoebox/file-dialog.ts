// A file that is not a picture: text (the start of it, Markdown formatted when Home Assistant's
// markdown element is on the page) or a video in the browser's player. Both offer Download.

import { mdiDownloadOutline, mdiImageEditOutline } from "@mdi/js";
import { css, type CSSResultGroup, html, nothing } from "lit";

import { alertBox, iconButton, messageOf, spinner } from "./common.js";
import { type DialogWidth, ShoeboxDialog } from "./dialog.js";
import { decodeStart, DOWNLOAD_URL, type Item, MARKDOWN, rangeSize, sizeText, TEXT_LIMIT } from "./files.js";
import { ShoeboxVideoEditor } from "./video-editor.js";

interface Text {
  text: string;
  size: number;
  shown: number;
}

export class ShoeboxFile extends ShoeboxDialog {
  static properties = { ...ShoeboxDialog.properties, _text: { state: true }, _video: { state: true }, _problem: { state: true } };

  static styles: CSSResultGroup = [
    ShoeboxDialog.styles,
    css`
      video.player { display: block; width: 100%; max-height: 70vh; background: #000; border-radius: var(--ha-border-radius-md, 8px); }
      pre.text { margin: 0; padding: var(--ha-space-3, 12px); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 70vh; overflow: auto;
        font-family: var(--ha-font-family-code, monospace); font-size: var(--ha-font-size-s, 12px); background: var(--secondary-background-color);
        border-radius: var(--ha-border-radius-sm, 4px); }
    `,
  ];

  declare _text: Text | null;
  declare _video: string;
  declare _problem: string;
  protected width: DialogWidth = "large";
  protected tall = true;
  item!: Item;
  kind: "text" | "video" = "text";

  static create(item: Item, kind: "text" | "video"): ShoeboxFile {
    const d = document.createElement("shoebox-file");
    d.item = item;
    d.kind = kind;
    d.heading = item.name;
    return d;
  }

  constructor() {
    super();
    this._text = null;
    this._video = "";
    this._problem = "";
  }

  connectedCallback(): void {
    super.connectedCallback();
    if (this._text || this._video || this._problem) return;
    if (this.kind === "video") this._openVideo();
    else void this._openText();
  }

  private get _url(): string {
    return `${DOWNLOAD_URL}?path=${encodeURIComponent(this.item.path)}`;
  }

  private async _openText(): Promise<void> {
    try {
      this._text = await this._readText();
    } catch (err) {
      this._problem = messageOf(err);
    }
  }

  // A video plays from its transcoded tier (a bounded H.264/MP4, never the raw file), served with
  // Range requests so it seeks without loading everything. The server already signed the URL (a
  // <video> cannot send the auth header) and versioned it by the file's mtime; removing the dialog
  // stops playback.
  private _openVideo(): void {
    if (this.item.video) this._video = this.item.video;
    else this._problem = this.host.t("video_unplayable");
  }

  // The start of a file through the download view, as Home Assistant's frontend reads files:
  // fetchWithAuth, with a Range request so large files cost no more than TEXT_LIMIT.
  private async _readText(): Promise<Text> {
    const r = await this.host.hass!.fetchWithAuth!(this._url, { headers: { Range: `bytes=0-${TEXT_LIMIT - 1}` } });
    if (r.status === 416) return { text: "", size: 0, shown: 0 }; // an empty file has no range
    if (!r.ok) throw new Error(((await r.json().catch(() => ({}))) as { message?: string }).message || r.statusText);
    const bytes = new Uint8Array(await r.arrayBuffer());
    const size = rangeSize(r.headers.get("Content-Range"), bytes.length);
    const text = decodeStart(bytes, size, this.host.lang);
    if (text === null) throw new Error(this.host.t("not_text"));
    return { text, size, shown: bytes.length };
  }

  private _md?: HTMLElement;

  private _markdown(text: string): HTMLElement {
    if (this._md) return this._md;
    const md = document.createElement("ha-markdown") as HTMLElement & { content: string; breaks: boolean };
    md.content = text;
    md.breaks = true;
    this._md = md;
    return md;
  }

  protected renderHeaderActions(): unknown {
    const t = this.host.t;
    // Edit video: lossless rotate, trim, and a Live Photo's hero frame, for a video the user may
    // change. The dialog shows each edit the clip supports (the hero only on a Live Photo).
    const editVideo =
      this.kind === "video" && this.item.write === true
        ? iconButton({ path: mdiImageEditOutline, label: t("edit_video"), slot: "headerActionItems", v: "edit-video",
            onClick: () => this.host.openDialog(ShoeboxVideoEditor.create(this.item)) })
        : nothing;
    return html`${editVideo}${iconButton({ path: mdiDownloadOutline, label: t("download"), slot: "headerActionItems", v: "download",
      onClick: () => void this.host.download(this.item) })}`;
  }

  protected renderBody(): unknown {
    const t = this.host.t;
    if (this._problem) return alertBox("warning", this._problem);
    if (this.kind === "video") {
      if (!this._video) return spinner();
      return html`<video class="player" controls autoplay playsinline preload="metadata" src=${this._video}
        @error=${() => (this._problem = t("video_unplayable"))}></video>`;
    }
    const r = this._text;
    if (!r) return spinner();
    const note = !r.size
      ? alertBox("brand", t("text_empty"))
      : r.shown < r.size
        ? alertBox("brand", t("text_truncated", { shown: sizeText(r.shown), size: sizeText(r.size) }))
        : nothing;
    const body = MARKDOWN.test(this.item.name) && customElements.get("ha-markdown")
      ? this._markdown(r.text)
      : html`<pre class="text">${r.text}</pre>`;
    return html`${note}${body}`;
  }
}

customElements.define("shoebox-file", ShoeboxFile);

declare global {
  interface HTMLElementTagNameMap {
    "shoebox-file": ShoeboxFile;
  }
}
