# Architecture

## Modules

| Module | Holds | Imports Home Assistant |
|--------|-------|------------------------|
| `library.py` | The chosen media folders: prefixed paths onto folders, listing them, moving between them | no |
| `media.py` | Within one media folder: paths kept below it, listing, patterns, rotation order, file operations | no |
| `imaging.py` | EXIF orientation, XMP crop, preparing a picture at a size | no |
| `video.py` | The video editor: a Live Photo's hero-frame time, display rotation and lossless trim, all metadata-only (the kit reads the metadata back) | no |
| `cache.py` | Prepared pictures on disk | no |
| `upload.py` | Upload names and placement | no |
| `errors.py` | Errors of the modules above, each with a translation key | no |
| `runtime.py` | `Shoebox`, the entry's runtime: the library of media folders, cache, rotations, the executor bridge | yes |
| `rotations.py` | Rotation state, kept in Home Assistant storage | yes |
| `__init__.py` | Setup, unload, removal | yes |
| `config_flow.py` | Config flow, options, the rotation subentry flow | yes |
| `services.py` | The file actions | yes |
| `grants.py` | Who may view and edit which folder: resources, the checks on resolved paths, the first grants (on the kit's `_kit/access.py`) | yes |
| `entity.py`, `image.py`, `button.py` | Rotation devices, image entities, Next buttons | yes |
| `views.py` | HTTP: panel pictures, uploads, downloads, device pictures, media source pictures | yes |
| `websocket.py` | The panel's commands | yes |
| `_kit/` | From ha-integration-kit: serving and registering the sidebar panel (`panel.py`), WebSocket command helpers, grants and their editor's commands (`access.py`) | yes |
| `media_source.py` | Rotations in the media browser | yes |
| `diagnostics.py` | Diagnostics | yes |
| `frontend/` | The panel, built from `frontend/src/` in the repository (Lit and TypeScript on the kit's `KitPanel`; `mise run frontend:build`) | |

The modules that do not import Home Assistant hold the file and picture logic. They are tested directly and fast, and stay that way.

## Data flow

### A rotation moves on

1. Pressing **Next** (`button.py`) calls `Rotations.async_advance` with the rotation's patterns.
2. It lists the chosen media folders (`Library.walk`, in the executor), takes the items its patterns select, minus exclusions (`media.select_pictures`), and the one after the current item (`media.advance`). An item is a picture or a video: a video (a Live Photo or any clip) rides the rotation as a still (its poster), so it is "just an image in the rotation"; plain files are never members.
3. The new state is saved to storage (with a short delay) and sent on the rotation's dispatcher signal.
4. The image entity writes its state; its `image_last_updated` is the time of the step, so dashboards fetch the new picture. For a video item the image is the poster (`Shoebox.video_poster`), and the entity advertises `live`, `motion_frames` and `duration` (`Shoebox.rotation_item`, refreshed on each step since attributes are read synchronously) so a consumer knows to request the motion frames; a plain picture is `live: false` with no frame count.

Turning or cropping a file calls `Rotations.async_file_changed`: rotations showing that file update the same way.

### A picture is shown

Every picture goes through `Shoebox.picture(path, width, height, fit)`:

1. The prefixed path is resolved below its media folder (`Library.resolve_file`).
2. A semaphore lets two pictures be prepared at a time; more requests wait.
3. `VariantCache.get` returns the stored picture or makes it with `imaging.render` (crop, orientation, scale, baseline JPEG) and stores it.

Who asks: the image entity (1280 × 1280, contain), the panel's render view (thumbnails, viewer, editor), the device view (any size) and the media source view (1920 × 1080 and thumbnails).

### A video is shown

Videos in the media folders are served by the video view (`/api/shoebox/video`) on the kit's `video` feature (`_kit/video.py`, ffmpeg; `runtime.video_poster/video_transcode/video_motion`), through the same `VariantCache` as pictures (each producer folds its own version, so neither evicts the other). A listing marks a video (`media.kind`) and the panel gets two signed, mtime-versioned URLs: a poster still (`poster=1`, a JPEG rendered from the hero frame or the clip midpoint, the grid thumbnail; a Live Photo's hero is rendered on the media timeline, ignoring the edit list — the hero's still-image-time is treated as a media time — so a trimmed clip's thumbnail is the same real frame at any window, never the black an edit-list seek past the window would give) and a play URL at a transcoded tier (`full`: a faststart H.264/MP4 bounded to 1080p, never the raw file). The view also serves the small-display motion frames (`motion=<i>`, baseline JPEGs) for other consumers, and the video editor's filmstrip (`strip=1&full=1&count=N&i=<i>`, one `motion(count=N)` pass sliced per frame; `full=1` samples the clip's full media length ignoring the edit list, so a trimmed clip still shows its whole range) and a live poster at an exact media time (`poster=1&full=1&at=<seconds>`). ffmpeg runs in the executor behind the same two-at-a-time semaphore as renders.

### A video is edited (hero frame, rotation, trim)

`video.py` is the video editor: three lossless, metadata-only edits that leave the audio/video `mdat` byte-for-byte identical and rewrite only bytes inside `moov`, mirroring how `imaging.py` writes the crop and orientation the kit reads. **Hero frame** — a Live Photo is a `.mov` with a timed-metadata track whose `com.apple.quicktime.still-image-time` sample marks the hero by its position on the track's timeline. Real iPhone clips place that single sample with a leading empty (dwell) edit in the track's edit list, so `set_still_image_time` rewrites the dwell's duration to land the hero on the chosen time (older single-sample `stts` layouts are still handled); the kit reads the time back. **Rotation** — `rotate` composes a quarter turn onto each video track's display matrix in the `tkhd` (the counterpart of the matrix the kit reads to report the display shape); a non-quarter-turn matrix, or a clip with no video track, is refused. **Trim** — `trim` windows the *played* range without shrinking the media: it rewrites only the video/audio tracks' edit lists in place to a single window edit (the same entry count, padded with zero-duration empties) and patches every track's and the movie's duration to that window, while leaving the Live Photo hero's metadata-track edit list untouched, so a trim never moves the hero. The full media length stays in the sample table, so `media_window` reads it back (full, start, end) and the editor can widen the window out again — the trim is non-destructive and reversible. Because the entry count does not change, no box grows and no chunk offset moves, so again the media is untouched. Each edit writes a temp file, re-parses it and verifies the result with the kit (the new still time, rotation or duration), and only then replaces the original atomically; an unrecognised layout is refused and the file left untouched. The panel's editor (`video-editor.ts`, opened from the video dialog) is one filmstrip spanning the clip's full media length — the strip and the scrubber poster request `full=1`, so an already-trimmed clip still shows its whole range — carrying the two trim handles (the current window) and, for a Live Photo, the hero marker (on the same media axis; pressing a marker grabs that marker, not the nearest one). Rotation is a header icon applied at once; trim and the hero share one Save header icon that writes whichever moved and reloads once (so neither discards the other's unsaved move), muted when nothing has moved from what is applied. It drives all three over `shoebox/video-stills` (played duration, full media length and current window, current still as a media time, filmstrip URLs), `shoebox/video-poster` (the live frame as a handle or marker drags), `shoebox/video-edit` (set the hero), `shoebox/video-rotate` and `shoebox/video-trim`, each needing the change grant; every edit bumps the file's mtime so the signed poster/thumb/play URLs refresh. The trim handles' maths is the panel's `video-math.ts`.

### The panel

The panel (`frontend/src/shoebox-panel.ts`) lists folders and draws the toolbar; each dialog is an element of its own in `frontend/src/shoebox/` (a name, the delete confirmation and Move in `dialog.ts`, the picture viewer and editor in `viewer.ts` with the crop in `crop.ts`, text and video in `file-dialog.ts`, Preview in `display.ts`), added to the page when it opens. It talks over the WebSocket (`websocket.py`: browse, folders, info, edit, video-stills, video-poster, video-edit, video-rotate, video-trim) and the file actions. A listing says whether the user may change the folder (`write`, and per item) and which grants they may change (`sharing`); the panel hides what they may not do, and **Who may view and edit** (`shoebox/sharing.ts`) shows the kit's grant editor for each of those. Its `<img>` elements cannot send the Authorization header, so picture URLs point at the render view and are signed for the user's connection (`async_sign_path`, one hour). Uploads go to the upload view as multipart and stream to a hidden temporary file. Downloads use the download view, with a URL the panel signs through Home Assistant's `auth/sign_path`. The video player plays from the video view's play tier (a bounded H.264/MP4, Range requests for seeking), a URL the server signs and versions by mtime like a poster but with a longer life (six hours), because every request while it plays and seeks needs a valid signature.

## Storage

| What | Where |
|------|-------|
| Options: media folders, cache size, sidebar | the config entry |
| Rotations: title, patterns and order | config subentries |
| Rotation state: file, position, count, last step, the pictures shown this round (shuffle) | `.storage/shoebox.rotations`, keyed by subentry id, versioned |
| Prepared pictures | `.cache/shoebox/`, one JPEG per key |
| Grants: who may view and edit which folder | `.storage/shoebox.access` (the kit's `_kit/access.py`) |

The cache key is a SHA-256 of a version number, the file's real path, size and modification time, the width, height and fit, and an extra marker (`nocrop` for the editor's uncropped base). Any change to the file gives a new key; old pictures age out. Bump `cache.VERSION` when `render` output changes.

## Design choices

**A media organizer first, with extras by use.** Home Assistant's media browser uploads and deletes; Shoebox adds what it lacks (folders, move, rename, safe uploads, thumbnails, rotate and crop). Rotations, device pictures and the media source build on that. They have no switches: nothing runs until a rotation is added. The only setting besides the cache is *Show in sidebar*, because per-user hiding cannot remove the panel for everyone.

**Chosen media folders, paths prefixed with the folder's name.** Shoebox works on the media folders chosen in setup, out of Home Assistant's `media_dirs`, so photos on a network share can be managed too, and folders not chosen (recordings, text-to-speech) stay out of reach. Every path starts with the folder's name, as Home Assistant's own media IDs do (`local/…`), also when only one folder is chosen: adding a folder later never changes existing paths, patterns or automations. `media.py` keeps working on one folder; `library.py` adds and removes the prefix.

**The panel survives a reload.** Options and rotations reload the entry. Taking the sidebar panel away and back on each reload made an open panel's page look it up in between and fail, so the panel stays registered across a reload and goes only when *Show in sidebar* is turned off, the entry is disabled (Home Assistant marks it disabled before unloading it) or Shoebox is removed.

**Configured in the UI only.** Integrations with a config flow do not take YAML; `cv.config_entry_only_config_schema` turns a leftover `shoebox:` into a repair.

**Rotations are config subentries.** They get Settings' own add, change and delete dialogs and a stable identity (the subentry id), so renaming keeps the entity, its area and customizations, and names are free text. The add flow previews what the patterns select.

**A device per rotation with an image and a Next button, and no rotation actions.** That is how core integrations expose things: entities usable from dashboards, automations, scenes and voice. Advancing is a button, not an action or an interval setting; Home Assistant's guidance is that user-chosen schedules belong in automations. Configuration has no actions because it lives in subentries.

**Edits are metadata.** EXIF orientation and the Adobe XMP crop keep the picture data untouched and the edits reversible, and other apps understand them. The cost: only JPEG can be edited, and most viewers ignore the crop.

**Video edits never touch `mdat`.** The hero-frame time, rotation and trim each rewrite only bytes inside `moov` (an edit-list dwell, a track's display matrix, or the video/audio tracks' edit lists and every track's durations with the entry count kept), so the audio/video data is bitwise identical and every result is verified by reading it back with the kit before the atomic replace. Trim never shrinks the sample table, so the full length survives and the window can be widened again; and it leaves the hero's metadata-track edit list alone, so it cannot move the hero. The cost of that safety: only a layout we fully recognise is rewritten — a clip that is not a Live Photo, has no quarter-turn matrix, or has no windowable video track is refused rather than guessed at, so no edit can corrupt a video.

**Devices get a stable URL with a token.** Devices such as ESPHome need a URL that does not change, their own size and baseline JPEG; they authenticate as Home Assistant's image view allows: with the image entity's own short-lived access token, which a device that talks to Home Assistant reads from `entity_picture`, or with a long-lived token in a header, the standard for Home Assistant's API. The device and media source views accept any user, so a device can use a user without admin rights; they serve only pictures of rotations: the current one, and through the media browser every picture a rotation's patterns select. Choose patterns with that in mind; folders no rotation selects follow the grants.

**A video rotation item is an image with extra options on the same device URL.** By default the device image URL (`/api/shoebox/image/<entity>`) returns the current item's poster still at the requested size, so an image-only consumer and existing panel code are unchanged. When the item is a video, the same endpoint and token also serve one baseline-JPEG motion frame with `?motion=<i>` (at the request's `width`/`height`); the frame sequence is the kit's one-pass `motion()` cache, its length defaulting to the item's advertised `motion_frames` and overridable with `count=<n>` or `fps=<f>`. The consumer picks the representation it can handle (a JPEG-only panel takes the motion frames; a video-capable browser plays the grant-gated MP4 tier of the standalone video view) and carries its own geometry and rate in the request — none is baked into shoebox. The MP4 tier stays on the grant-gated, signed video view (`/api/shoebox/video`), which is the browser/media-browser path; the device URL carries only the still and the motion frames, which is what a token-authenticated display needs.

**Sized for hundreds of pictures.** Listing walks the chosen media folders on demand, with no index or watcher. That keeps the code small; revisit if real use passes a few thousand files.

**Media players get their own view.** Home Assistant signs media source URLs for its content user, who has no grants, so the render view cannot serve them.

**Grants per folder: who, what, where.** Home Assistant has admins and users and nothing per folder, so Shoebox uses the kit's grants. A household's need is "the children change their own folder, everyone sees the family pictures, grandma sees the 2025 album": so a grant names any folder (and covers everything below it), or every media folder. The grants that apply to a path are those on its folder and every folder above it; to show who may do what, the sharing dialog is one list of who, what and where (a path to type, `*` for every media folder), through Shoebox's own `shoebox/grants` commands, since the kit's work one resource at a time and do not know that a folder covers those below it. Someone with a grant further down may open the folders on the way to it and sees in them only that way, so a grant never shows the files or folders beside it. Two levels, *view* and *edit*, because that is what a file manager needs; *edit* is the kit's `edit`, which also lets that person choose who may view and edit their folder, since deleting and renaming are managing it, not using it (the kit's `control`). Checks run on the resolved path, after the path is checked against the media folders and before anything is read or changed. Nothing granted is refused, admins included (the kit's rule); on a new install (and the update from before grants) Shoebox sets its first grants once, giving admins and automations what they had before; grants removed later stay removed. A folder that is renamed or moved keeps its grants and so do the folders below it; deleted, their grants go. Shoebox draws its own grant editor (`frontend/src/shoebox/grant-editor.ts`): the kit has none, since what a grant covers is the integration's to say.

**Refusals are 403.** Home Assistant's `require_admin` answers 401, which its ban middleware counts as a failed login. The views check grants themselves and answer 403.

**Deletes are final, as in Home Assistant.** Home Assistant's media browser deletes a file at once, after a confirmation, and has no trash; backups that include the media folder are how files come back. Shoebox does the same: the panel asks first, and the delete action says it cannot be undone. Unlike Home Assistant, Shoebox also deletes folders, with everything in them, since it creates them too.

**Home Assistant 2026.12 or newer** (the version the tests run on). Setup and unload return a bool, which 2026.10 requires and later versions accept from custom integrations.
