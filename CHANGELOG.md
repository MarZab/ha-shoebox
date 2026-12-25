# Changelog

All notable changes to Shoebox are listed here. Versions follow Home Assistant: `2026.12.3` is the first release built and tested with Home Assistant 2026.12.3. Versions up to 0.7.0 were numbered on their own.

## 2026.12.4

Built and tested with Home Assistant 2026.12.4.

- **The dialogs are Home Assistant's own.** On a phone, rename, move, delete and who may view and edit are
  sheets at the bottom, closed by swiping them down. Pictures, videos, texts and the editors fill the
  screen. All stay above the phone's keyboard.
- A tap outside closes a dialog, unless something in it is not saved.
- **Videos play at 720p**: at most 1280 pixels on the long edge (was 1080) and 3 Mbit/s (was no limit). Each
  is prepared again the first time it is played. An address of your own to `/api/shoebox/video` takes
  `tier=540p`, `720p` or `1080p`; `preview` and `full` are refused.
- Shoebox also leaves the sidebar when it is disabled while its setup keeps failing.

## 2026.12.3

Built and tested with Home Assistant 2026.12.3; still runs on 2026.12.0 and later. The version number
now follows Home Assistant: this is the release after 0.7.0.

- **Messages can be closed while a dialog is open**, and errors are red. They show at the top
  while the upload list is open.
- **Paths name exactly one file**: a space at the start or end of a path is part of the name.
  Deleting, renaming, moving or editing `a.jpg ` (with a space) no longer acts on `a.jpg`.
- Renaming to a name that starts with a dot, creating such a folder, and creating a folder in or
  uploading to a hidden folder are refused: the result would not show in any listing.
- A move to another disk that fails part way leaves nothing at the target, so it can be tried
  again; the original stays, and goes only once the copy is safely on the disk.
- Moving something into a hidden folder is refused, as creating and uploading there are.
- What an interrupted move leaves behind (a hidden `.move-…` folder) is named in the log.
- `shoebox.list` refuses a pattern that takes more than a second to match, and saving a rotation
  finds such a pattern without stalling Home Assistant.
- A pattern whose speed could not be tried is refused with a message that says so.
- **Edits of one file no longer get in each other's way**: they are applied one after the other, and
  a file that is being moved, renamed or deleted is not brought back by an edit. A change that had
  to wait checks again whether the person may still make it.
- Editing a video updates the rotations that show it, as editing a picture does; a rotation's image
  entity never shows `live`, `motion_frames` or `duration` of the item before it.
- A file added to a folder while the folder moves to another disk stays where it was, instead of
  being deleted with the original.
- **Video edits refuse files they do not fully understand**: a damaged or unusual video is left as it
  was instead of being written to, and trimming refuses a video that plays several segments or at
  another speed. The hero frame of a trimmed Live Photo can be set anywhere in the full clip.
- **Trimming a video keeps sound and picture together**: sound that starts later than the picture,
  and the small offsets most cameras and converters write, stay as they were through every trim,
  and widening the clip again restores them. A video whose sound could not follow the picture, or
  whose picture starts late, is refused and left unchanged.
- The video editor opens for videos whose full length cannot be read.
- Videos play with the cache turned off or full, and a video is prepared once however many parts the
  player asks for. Pictures no longer wait for videos being prepared.
- Videos keep their shape in a rotation's image entity, on devices and in the media browser,
  instead of being cropped to a square or a wide frame. A device that asks without `fit` gets
  `contain`, as documented and as for pictures: add `fit=cover` for a video image of exactly the
  size asked for.
- Addresses answer with the right status: 500 or 503 when Home Assistant cannot read a file or
  Shoebox is not loaded, and 400 for a time that is not a number, instead of 404 or an error.
- Error messages no longer show where files are on the host when a copy or ffmpeg fails.
- The panel lists the folder again when the connection to Home Assistant is back, and a picture that
  does not load no longer keeps the editor's buttons disabled. When a video's trim is saved but its
  hero frame is refused, the editor knows the trim is in the file.

## 0.7.0

- **Videos**: videos in your media folders now show in the panel alongside pictures, with a poster
  and playback, served at the size and format each viewer can handle.
- **Lossless video editor**: rotate a video, and trim its start and end, without re-encoding —
  both are written into the file's own metadata (the display matrix and the edit list), so they
  keep full quality and can be undone later. Trimming keeps a Live Photo's hero frame on the same
  moment.
- **Live Photo hero frame**: choose which frame a Live Photo shows as its still, set losslessly
  through the clip's edit-list dwell.
- Pictures now go through the kit's shared imaging pipeline: rendered to size, correctly rotated,
  and cached under `.cache/shoebox/`.
- Built on ha-integration-kit v2026.12.2.1 (Home Assistant 2026.12.2).

## 0.6.0

- **Who may view and edit**: share folders with people. Each person may *view* or *edit* any folder and everything in it, or every media folder, set in the panel with the people icon. Lists, search, pictures, downloads, uploads and every action follow it; the panel shows only what they may see, and is in every user's sidebar once a folder is shared with someone who is not an admin (only admins have it until then, as before). After the update admins (every admin user) and automations may change everything, as before, and nobody else sees anything until you share. Someone with a folder further down sees only the way to it.
- A user without the right gets *403 Forbidden* from Shoebox's picture, upload and download addresses instead of *401*, which Home Assistant counted as a failed login (a "Login attempt failed" notification and a step towards an IP ban).
- A renamed or moved folder keeps who may view and edit it, and so do the folders in it; a deleted one takes their grants with it.
- Deleting the integration also removes its grants and its whole cache folder (`.cache/shoebox/`); the media files stay.
- The panel is built on Home Assistant's own buttons, switches, fields and dialogs, so it looks and behaves like the rest of Home Assistant (theme, dark mode, focus and hover).
- **Diagnostics** no longer hold the names of your media folders, rotation patterns or the pictures rotations show: they count them instead (folders, patterns, pictures, cache use).
- Rotation state saved by a newer Shoebox keeps what that release added; a file from a newer major version stops Shoebox with a message instead of being written over.
- Fields a newer Shoebox adds inside a rotation's saved state are kept and written back with that rotation, not dropped.

## 0.5.0

- **Requires Home Assistant 2026.12 or newer.**
- HACS installs Shoebox from the release's `shoebox.zip`, which carries the built panel.
- If the panel's files are missing, Shoebox says so and asks to reinstall it, instead of showing an empty panel.

## 0.4.0

- **Videos play in the panel**: click one, or **Open** in its menu. Any format your browser can play opens (MP4 and WebM everywhere, `.mov`, `.mkv` and others in some browsers); a video that does not play says so and can be downloaded.

## 0.3.0

- **Preview** in the picture viewer and a picture's menu: every device URL option on one picture, with a live preview and the parameters to copy.
- The device URL can prepare pictures for e-paper and other limited displays: palettes (black and white, greys, 6 and 7 colour e-paper, or your own colours), dithering, PNG or BMP, and contrast, saturation and brightness.

## 0.2.1

- iPhone photos saved as JPEG with an HDR gain map or depth map (MPO) can be turned and cropped; the extra images in them are kept.

## 0.2.0

- With only one media folder chosen, the panel opens it directly, as Home Assistant's media browser does.
- Reloading Shoebox (after changing options or rotations) no longer breaks an open panel.
- Release notes on GitHub, which HACS shows when updating, come from this changelog.

## 0.1.0

The first release.

- Media folder management: folders, upload, move, rename, delete, rotate and crop.
- Works on one or more of Home Assistant's media folders, chosen at setup; paths start with the folder's name, such as `local/Family/beach.jpg`.
- Text files open read-only in the panel; any file can be downloaded.
- Rotations: rotating pictures from the media folder, with an image entity and a Next button per rotation.
- A rotation shows the pictures of all its patterns; patterns starting with `!` leave pictures out.
- Rotations can shuffle: every picture once per round, in random order.
- A sized picture URL per rotation for devices such as ESPHome displays. ESPHome opens it with the image entity's own access token, without a long-lived token.
- Rotations in Home Assistant's media browser, for media players and Chromecast.
- Diagnostics, and English and Slovenian translations of the integration and the panel.
