// The panel's upload queue: files go to the upload view one request each, a few at a time, with
// their progress. A file that fails keeps its error in the list and the others go on. When every
// file is there, the list empties itself after a moment; with an error it stays until clear().
// It draws nothing: the panel shows `items` (tested in frontend/test/shoebox/upload-queue.test.ts).

import type { Host } from "./common.js";
import { UPLOAD_URL } from "./files.js";

const PARALLEL = 3;
const HIDE_MS = 4000;

export interface Upload {
  readonly file: File;
  readonly folder: string;
  state: "wait" | "busy" | "done" | "error";
  /** 0 to 1. */
  progress: number;
  /** What went wrong, for the user ("" without an error). */
  error: string;
  /** Where the file is now: the server picks a free name. */
  path?: string;
}

export interface UploadEvents {
  /** The list, a state or a progress changed. */
  changed(): void;
  /** A file is in its folder. */
  uploaded(upload: Upload): void;
}

export class UploadQueue {
  items: Upload[] = [];
  private _hideTimer?: ReturnType<typeof setTimeout>;

  /** `host` gives the login and the texts, read when they are needed. */
  constructor(
    private readonly _host: Pick<Host, "hass" | "t">,
    private readonly _events: UploadEvents,
  ) {}

  /** Files are waiting or on their way. */
  get busy(): boolean {
    return this.items.some((u) => u.state === "busy" || u.state === "wait");
  }

  /** Uploads files into a folder; a list that is finished makes room for the new one. */
  add(files: File[], folder: string): void {
    if (!files.length) return;
    const added = files.map((file): Upload => ({ file, folder, state: "wait", progress: 0, error: "" }));
    this.items = [...(this.busy ? this.items : []), ...added];
    this._pump();
    this._events.changed();
  }

  /** Empties the list (offered only when nothing is on its way). */
  clear(): void {
    clearTimeout(this._hideTimer);
    this.items = [];
    this._events.changed();
  }

  private _pump(): void {
    while (this.items.filter((u) => u.state === "busy").length < PARALLEL) {
      const next = this.items.find((u) => u.state === "wait");
      if (!next) break;
      next.state = "busy";
      void this._send(next).then(() => {
        this._pump();
        this._events.changed();
        if (next.state === "done") this._events.uploaded(next);
      });
    }
    clearTimeout(this._hideTimer);
    if (this.items.length && this.items.every((u) => u.state === "done")) {
      this._hideTimer = setTimeout(() => this.clear(), HIDE_MS);
    }
  }

  private async _send(u: Upload): Promise<void> {
    const auth = this._host.hass?.auth;
    try {
      if (auth?.expired && auth.refreshAccessToken) await auth.refreshAccessToken();
    } catch {
      /* the request below reports it */
    }
    const token = auth?.accessToken || auth?.data?.access_token;
    await new Promise<void>((resolve) => {
      const xhr = new XMLHttpRequest(); // fetch() has no upload progress
      xhr.open("POST", `${UPLOAD_URL}?folder=${encodeURIComponent(u.folder)}`);
      if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          u.progress = e.loaded / e.total;
          this._events.changed();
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
          u.error = body.message || this._host.t("http_error", { status: xhr.status });
        }
        resolve();
      };
      xhr.onerror = () => {
        u.state = "error";
        u.error = this._host.t("network_error");
        resolve();
      };
      const form = new FormData();
      form.append("file", u.file, u.file.name);
      xhr.send(form);
    });
  }
}
